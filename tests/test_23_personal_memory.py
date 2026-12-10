"""Long-term personal memory: automatic extraction from chat, PostgreSQL persistence across sessions,
updates that keep history, relevant-only retrieval, per-user isolation."""
import pytest
from sqlalchemy import select

from app.extensions import db
from app.models import PersonalMemory, User
from app.utils.errors import AIServiceError

INTRO = ("I am Rajapandi. I live in Chennai. I am a Frontend Angular Developer. I have 5.5+ years of Angular "
         "experience. I work at OASYS Cybernetics Pvt Ltd. I am learning Generative AI fundamentals and "
         "Machine Learning.")


def chat(client, message, session_id=None, user="1"):
    body = {"message": message}
    if session_id:
        body["session_id"] = session_id
    r = client.post("/api/v1/chat/messages", json=body, headers={"X-User-Id": user})
    assert r.status_code == 201, (message, r.get_json())
    return r.get_json()["data"]


def reply(d):
    return d["assistant_message"]["content"]


def memories(client, user="1", **params):
    return client.get("/api/v1/memory/memories", query_string=params, headers={"X-User-Id": user}).get_json()["data"]


def last_system_prompt(fake_ai):
    return [c for c in fake_ai.calls if c[0] == "text"][-1][1]


def offline(fake_ai):
    """No OpenAI: classification uses keyword rules and replies come from the stored data (deterministic)."""
    fake_ai.available = False
    return fake_ai


@pytest.fixture(autouse=True)
def _offline_text(fake_ai, monkeypatch):
    original = fake_ai.chat_text

    def chat_text(*a, **k):
        if not fake_ai.available:
            raise AIServiceError("AI service quota exhausted.", status=503, code="AI_QUOTA_EXCEEDED")
        return original(*a, **k)

    monkeypatch.setattr(fake_ai, "chat_text", chat_text)


@pytest.fixture
def two_users(app):
    with app.app_context():
        db.session.add_all([User(name="Default User"), User(name="Second User", email="second@example.com")])
        db.session.commit()
        db.session.remove()


# --- Test 1: save memory -------------------------------------------------------------------------------
def test_disclosure_is_saved_automatically_with_keys_and_acknowledged(client, fake_ai):
    offline(fake_ai)
    d = chat(client, INTRO)
    saved = d["data"]["memory_saved"]
    keys = {m["memory_key"] for m in saved}
    assert {"personal_profile:name", "career:company", "career:experience", "learning:machine_learning"} <= keys
    assert "Personal Memory" in reply(d)                      # small confirmation in the chat reply
    rows = memories(client)
    assert all(m["source"] == "chat_auto" and m["memory_key"] for m in rows)
    assert any("OASYS Cybernetics" in m["content"] for m in rows)

    # Saying the same thing again creates no duplicates.
    again = chat(client, INTRO)
    assert not again["data"].get("memory_saved")
    assert len(memories(client)) == len(rows)


def test_questions_and_casual_chat_are_not_saved(client, fake_ai):
    offline(fake_ai)
    for msg in ("What is machine learning?", "Hi", "Can you help me learn Angular signals?",
                "I am feeling great today and I love biryani"):
        d = chat(client, msg)
        assert not (d.get("data") or {}).get("memory_saved"), msg
    assert memories(client) == []


# --- Test 2: new conversation "Tell me about myself" ---------------------------------------------------
def test_new_session_tell_me_about_myself_uses_saved_memories(client, fake_ai):
    offline(fake_ai)
    first = chat(client, INTRO)
    d = chat(client, "Tell me about myself")                  # no session_id -> a brand new conversation
    assert d["session_id"] != first["session_id"]
    assert d["intent"] == "PROFILE_QUERY"
    text = reply(d)
    for fact in ("Rajapandi", "OASYS Cybernetics", "5.5", "Machine Learning"):
        assert fact in text, (fact, text)


def test_tell_me_about_myself_prompt_contains_facts_for_the_ai(client, fake_ai):
    offline(fake_ai)
    chat(client, INTRO)
    fake_ai.available = True
    chat(client, "Tell me about myself")
    sp = last_system_prompt(fake_ai)
    assert "OASYS Cybernetics" in sp and "Chennai" in sp


# --- Test 3: refresh / later question about learning ---------------------------------------------------
def test_what_am_i_learning_after_reload(client, fake_ai, ctx):
    offline(fake_ai)
    chat(client, INTRO)
    db.session.remove()                                       # nothing cached in the session: read from PostgreSQL
    d = chat(client, "What technologies am I learning?")
    assert d["intent"] == "LEARNING_PROGRESS"
    assert "Machine Learning" in reply(d) and "Generative AI" in reply(d)


# --- Test 4: update supersedes and keeps history -------------------------------------------------------
def test_completed_course_updates_memory_and_keeps_history(client, fake_ai, ctx):
    offline(fake_ai)
    chat(client, INTRO)
    d = chat(client, "I have completed my Generative AI fundamentals course")
    saved = d["data"]["memory_saved"]
    assert saved and saved[0]["action"] == "updated" and "Completed" in saved[0]["content"]
    active = [m for m in memories(client) if m["memory_key"] == saved[0]["memory_key"]]
    assert len(active) == 1 and "Completed" in active[0]["content"]
    archived = db.session.scalars(select(PersonalMemory).where(PersonalMemory.memory_key == saved[0]["memory_key"],
                                                               PersonalMemory.is_active.is_(False))).all()
    assert archived and "Learning" in archived[0].content       # the earlier fact is kept as history
    # It is a memory update, not an unscheduled activity check-in.
    assert d["intent"] == "GENERAL_CHAT"


def test_company_change_keeps_old_company_as_history(client, fake_ai, ctx):
    offline(fake_ai)
    chat(client, "I work at OASYS Cybernetics Pvt Ltd.")
    chat(client, "I work at Zoho Corporation.")
    current = [m for m in memories(client) if m["memory_key"] == "career:company"]
    assert len(current) == 1 and "Zoho" in current[0]["content"]
    old = db.session.scalars(select(PersonalMemory).where(PersonalMemory.memory_key == "career:company",
                                                          PersonalMemory.is_active.is_(False))).all()
    assert len(old) == 1 and "OASYS" in old[0].content
    fake_ai.available = True
    chat(client, "Where did I work before?")
    assert "OASYS" in last_system_prompt(fake_ai)              # history offered only for past-tense questions


# --- Test 5: user isolation ----------------------------------------------------------------------------
def test_memories_are_isolated_per_user(client, fake_ai, two_users):
    offline(fake_ai)
    chat(client, INTRO, user="1")
    assert memories(client, user="2") == []
    d = chat(client, "Tell me about myself", user="2")
    assert "OASYS" not in reply(d) and "Rajapandi" not in reply(d)
    chat(client, "I work at Infosys.", user="2")
    assert [m["content"] for m in memories(client, user="2")] == ["Works at Infosys."] or \
        all("Infosys" in m["content"] for m in memories(client, user="2"))
    assert not any("Infosys" in m["content"] for m in memories(client, user="1"))


# --- Test 6: restart (new app instance, same database) -------------------------------------------------
def test_memories_survive_a_new_app_instance(app, client, fake_ai):
    offline(fake_ai)
    chat(client, INTRO)
    from app import create_app

    with app.app_context():
        db.session.remove()
        db.engine.dispose()                                   # drop every pooled connection, like a process exit
    restarted = create_app("testing")
    d = chat(restarted.test_client(), "Tell me about myself")
    assert "OASYS Cybernetics" in reply(d)


# --- relevance -----------------------------------------------------------------------------------------
def test_only_relevant_memories_are_injected(client, fake_ai):
    offline(fake_ai)
    chat(client, INTRO)
    chat(client, "I am working on the HMIS project.")
    fake_ai.available = True
    chat(client, "What AI topics am I learning?")
    sp = last_system_prompt(fake_ai)
    assert "Machine Learning" in sp and "OASYS" not in sp and "HMIS" not in sp


def test_style_preferences_apply_to_every_answer(client, fake_ai):
    offline(fake_ai)
    chat(client, "I prefer short answers with practical examples.")
    assert any(m["category"] == "preference" for m in memories(client))
    fake_ai.available = True
    chat(client, "Explain closures in JavaScript")
    assert "practical examples" in last_system_prompt(fake_ai)


def test_search_by_category_and_text(client, fake_ai):
    offline(fake_ai)
    chat(client, INTRO)
    learning = memories(client, category="learning")
    assert learning and all(m["category"] == "learning" for m in learning)
    assert all("OASYS" in m["content"] for m in memories(client, q="OASYS"))


# --- AI extraction path --------------------------------------------------------------------------------
def test_ai_extraction_used_when_enabled_and_falls_back_on_bad_output(app, client, fake_ai):
    app.config["MEMORY_AI_EXTRACTION"] = True
    try:
        fake_ai.json_responses += [
            {"intent": "GENERAL_CHAT", "entities": {}},
            {"memories": [{"category": "project", "key": "no_show_prediction", "title": "No-Show Prediction",
                           "content": "Works on the No-Show Prediction project.", "confidence": 0.9},
                          {"category": "career", "key": "guess", "title": "x", "content": "Unsure", "confidence": 0.3}]},
        ]
        d = chat(client, "I am building a No-Show Prediction model for clinics.")
        assert [m["memory_key"] for m in d["data"]["memory_saved"]] == ["project:no_show_prediction"]

        # Malformed AI output -> rule-based extraction still saves the fact.
        fake_ai.json_responses += [{"intent": "GENERAL_CHAT", "entities": {}}, {"unexpected": True}]
        d = chat(client, "I work at OASYS Cybernetics Pvt Ltd.")
        assert any(m["memory_key"] == "career:company" for m in d["data"]["memory_saved"])
    finally:
        app.config["MEMORY_AI_EXTRACTION"] = False


def test_extraction_can_be_switched_off(app, client, fake_ai):
    offline(fake_ai)
    app.config["MEMORY_AUTO_EXTRACT"] = False
    try:
        chat(client, INTRO)
        assert memories(client) == []
    finally:
        app.config["MEMORY_AUTO_EXTRACT"] = True


# --- real messages from the end-to-end run (keyword fallback, OpenAI without credits) -------------------
def test_combined_sentences_are_split_into_clean_facts(client, fake_ai):
    offline(fake_ai)
    chat(client, "Hi, my name is Rajapandi and I live in Chennai.")
    chat(client, "I am a Frontend Angular Developer at OASYS Cybernetics Pvt Ltd with 5.5+ years of experience.")
    chat(client, "I am working on the HMIS project and building a Personal AI Assistant, a No-Show Prediction "
                 "model and an AI Chatbot.")
    by_key = {m["memory_key"]: m["content"] for m in memories(client)}
    assert by_key["personal_profile:name"] == "Rajapandi"
    assert by_key["career:company"] == "Works at OASYS Cybernetics Pvt Ltd."
    assert {"project:hmis", "project:personal_ai_assistant", "project:ai_chatbot"} <= set(by_key)


def test_goal_and_skill_statements_are_acknowledged_not_answered_as_queries(client, fake_ai):
    offline(fake_ai)
    d = chat(client, "My goal is to become an AI Engineer.")
    assert d["intent"] == "GENERAL_CHAT" and "Personal Memory" in reply(d)
    assert "haven't set any goals" not in reply(d)
    d = chat(client, "My skills are Angular, TypeScript and RxJS.")
    assert d["intent"] == "GENERAL_CHAT" and "Skilled in RxJS" in reply(d)
    # A single-day goal stays a daily goal and is not stored as long-term memory.
    chat(client, "My goal is to finish the API module today.")
    assert not [m for m in memories(client) if "API module" in m["content"]]
    # Questions keep their own intent.
    assert chat(client, "What are my skills?")["intent"] == "PROFILE_QUERY"


# --- bug: "My current projects are:" + numbered list was not saved ------------------------------------
PROJECTS_MSG = """My current projects are:
1. Tamil Nadu Government HMIS.
2. Personal AI Assistant using Angular, Flask and PostgreSQL.
3. HMIS OP Patient No-Show Prediction using Machine Learning.
4. Generative AI chatbot."""
PROJECTS = ("Tamil Nadu Government HMIS", "Personal AI Assistant using Angular, Flask and PostgreSQL",
            "HMIS OP Patient No-Show Prediction using Machine Learning", "Generative AI chatbot")


def test_numbered_project_list_is_saved_and_retrieved_in_a_new_session(client, fake_ai, ctx):
    offline(fake_ai)
    first = chat(client, PROJECTS_MSG)
    assert len(first["data"]["memory_saved"]) == 4 and first["intent"] == "GENERAL_CHAT"
    rows = db.session.scalars(select(PersonalMemory).where(PersonalMemory.category == "project",
                                                           PersonalMemory.is_active.is_(True))).all()
    assert len(rows) == 4 and all(r.user_id == 1 and r.source == "chat_auto" for r in rows)
    d = chat(client, "Tell me my current projects.")            # new conversation
    assert d["session_id"] != first["session_id"] and d["intent"] == "PROFILE_QUERY"
    for p in PROJECTS:
        assert p in reply(d), (p, reply(d))
    chat(client, PROJECTS_MSG)                                 # repeating it creates no duplicates
    assert len([m for m in memories(client) if m["category"] == "project"]) == 4


def test_bulleted_skill_and_learning_lists(client, fake_ai):
    offline(fake_ai)
    chat(client, "My skills are:\n- Angular\n- Node.js\n- Python\nI am currently learning:\n* Generative AI\n* Machine Learning")
    keys = {m["memory_key"] for m in memories(client)}
    assert {"skill:angular", "skill:node_js", "skill:python", "learning:generative_ai", "learning:machine_learning"} <= keys


def test_rules_used_when_ai_extraction_finds_nothing(app, client, fake_ai):
    app.config["MEMORY_AI_EXTRACTION"] = True
    try:
        fake_ai.json_responses += [{"intent": "GENERAL_CHAT", "entities": {}}, {"memories": []}]
        chat(client, PROJECTS_MSG)
        assert len([m for m in memories(client) if m["category"] == "project"]) == 4
    finally:
        app.config["MEMORY_AI_EXTRACTION"] = False

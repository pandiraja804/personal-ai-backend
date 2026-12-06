"""Rule-based assistant skills with OpenAI unavailable (no credits).

Bug: "hi, what is my name?" fell through to GENERAL_CHAT, which only OpenAI could answer, so the user saw
"AI-generated answers are temporarily unavailable". Every intent below must now answer from the database
or deterministic logic, honestly, without OpenAI.
"""
import pytest

from tests.test_13_chat_dates import NoCreditsAI, ask, week  # noqa: F401  (fixture re-used: Dec 7-13, 35 items)


def reply(d):
    return d["assistant_message"]["content"]


@pytest.fixture
def named(client):
    client.put("/api/v1/memory/profile", json={"name": "Raja", "occupation": "Full-stack developer",
                                               "skills": ["Python", "Angular"], "learning_interests": ["AI agents"]})


# ---------- greeting + profile

def test_greeting_without_and_with_name(client, week):
    d = ask(client, "hello")
    assert d["intent"] == "GREETING" and reply(d).startswith("Hi! How can I help you today?")
    client.put("/api/v1/memory/profile", json={"name": "Raja"})
    assert reply(ask(client, "Vanakkam")).startswith("Vanakkam Raja!")


def test_hi_what_is_my_name(client, week, named):
    d = ask(client, "hi, what is my name?")
    assert d["intent"] == "PROFILE_QUERY" and d["ai_fallback_used"] is True
    assert reply(d) == "Hi Raja! Your name is Raja."


NAME_QUESTIONS = [
    "What is my name?", "Can you tell my name?", "Do you know my name?", "Tell me my name.", "What is my full name?",
    "Do you remember my name?", "What do you call me?", "En peru enna?", "En peyar enna?", "Enna peru?",
    "En peyar sollu.", "Enna peru sollu?", "En name enna?", "En peru sollu.", "Unakku en name theriyuma?",
]


@pytest.mark.parametrize("question", NAME_QUESTIONS)
def test_name_question_variations(client, week, question):
    # name comes from the database (set here via the API), never hardcoded in the code
    client.post("/api/v1/memory/memories", json={"category": "goal", "content": "Become an AI engineer", "importance": 5})
    client.put("/api/v1/memory/profile", json={"name": "Kavitha"})
    NoCreditsAI.calls = 0
    d = ask(client, question)
    assert d["intent"] == "PROFILE_QUERY", question
    assert reply(d) == "Your name is Kavitha."            # exact: no schedule or memory text injected
    assert NoCreditsAI.calls <= 1                         # at most the failed phrasing attempt; answer is from DB


@pytest.mark.parametrize("question", ["Who am I?", "Naan yaaru?", "நான் யார்?"])
def test_who_am_i_is_identity_only(client, week, named, question):
    d = ask(client, question)
    assert d["intent"] == "PROFILE_QUERY" and reply(d) == "You are Raja."   # no skills/goals/schedule


def test_name_statement_is_not_a_question(client, week, named):
    assert ask(client, "My name is Arun")["intent"] == "GENERAL_CHAT"


def test_name_unknown_is_honest(client, week):
    d = ask(client, "what is my name?")
    assert "I don't know your name yet" in reply(d)


@pytest.mark.parametrize("question,expected", [
    ("What is my current profession?", "Your current profession is Full-stack developer."),
    ("who am I?", "You are Raja."),
    ("Tell me about myself", "Skills: Python, Angular."),
    ("en peyar enna", "Your name is Raja."),
])
def test_profile_questions(client, week, named, question, expected):
    d = ask(client, question)
    assert d["intent"] == "PROFILE_QUERY" and expected in reply(d)


def test_profession_missing_is_honest(client, week):
    assert "I don't have your profession saved yet" in reply(ask(client, "what is my job?"))


def test_profile_isolation(client, week, named, app):
    from app.extensions import db
    from app.models import User
    with app.app_context():
        db.session.add(User(id=2, name="Default User"))
        db.session.commit()
    r = client.post("/api/v1/chat/messages", json={"message": "what is my name?"}, headers={"X-User-Id": "2"})
    assert "Raja" not in reply(r.get_json()["data"])


def test_personal_memory_query(client, week):
    client.post("/api/v1/memory/memories", json={"category": "goal", "content": "Become an AI engineer"})
    d = ask(client, "What do you remember about me?")
    assert d["intent"] == "PERSONAL_MEMORY_QUERY" and "Become an AI engineer" in reply(d)


# ---------- schedule intelligence (existing behaviour preserved)

def test_schedule_period_still_works(client, week):
    d = ask(client, "dec 07 afternoon what plan")
    assert [i["activity"] for i in d["data"]["schedule"]["items"]] == ["AI problem-solving practice", "HMIS project work"]


def test_next_activity(client, week, freeze):
    freeze("2026-12-07 10:30")
    d = ask(client, "what is my next task?")
    assert d["intent"] == "NEXT_ACTIVITY" and d["data"]["next"][0]["activity"] == "Learn AI"


def test_free_time_full_day_and_period(client, week):
    d = ask(client, "when am I free on dec 7?")
    assert d["intent"] == "FREE_TIME"
    assert d["data"]["free_slots"] == [{"start": "10:00", "end": "11:00"}, {"start": "13:00", "end": "14:00"},
                                       {"start": "19:00", "end": "21:00"}]
    assert "Total free: 4h 0m" in reply(d)
    d = ask(client, "free time on dec 7 afternoon")
    assert d["data"]["free_slots"] == [{"start": "13:00", "end": "14:00"}]


def test_free_time_today_counts_from_now(client, week, freeze):
    freeze("2026-12-07 15:00")
    d = ask(client, "am I free today?")
    assert d["data"]["free_slots"] == [{"start": "19:00", "end": "21:00"}] and "(from now)" in reply(d)


# ---------- create / update / complete (validated, confirmed)

def test_add_activity_with_confirmation(client, week):
    d = ask(client, "add Gym on dec 8 at 7 PM")
    assert d["intent"] == "SCHEDULE_ADD" and d["data"]["status"] == "pending_confirmation"
    assert "No end time given, so I used 1 hour" in reply(d)
    assert len(client.get("/api/v1/schedules?date=2026-12-08").get_json()["data"]["items"]) == 5  # not saved yet
    d = ask(client, "yes")
    assert d["intent"] == "CONFIRMATION" and "Added! 'Gym'" in reply(d)
    items = client.get("/api/v1/schedules?date=2026-12-08").get_json()["data"]["items"]
    assert ("19:00", "20:00", "Gym") in [(i["start_time"], i["end_time"], i["activity"]) for i in items]


def test_add_with_range_and_overlap_warning(client, week):
    d = ask(client, "add Team call on dec 9 from 3 pm to 4 pm")
    assert d["data"]["action"]["payload"]["entry"] == {"date": "2026-12-09", "start_time": "15:00",
                                                       "end_time": "16:00", "activity": "Team call", "notes": None}
    assert "HMIS project work" in reply(d)  # overlap is mentioned


def test_add_missing_details(client, week):
    assert "I need a start time" in reply(ask(client, "add gym on dec 8"))


def test_update_offline_with_confirmation(client, week):
    d = ask(client, "move dinner time on dec 7 to 8 PM")
    assert d["intent"] == "SCHEDULE_UPDATE" and d["data"]["status"] == "pending_confirmation"
    ask(client, "yes")
    items = client.get("/api/v1/schedules?date=2026-12-07").get_json()["data"]["items"]
    dinner = next(i for i in items if i["activity"] == "Dinner time")
    assert (dinner["start_time"], dinner["end_time"], dinner["original"]["start_time"]) == ("20:00", "21:00", "18:00")


def test_complete_activity(client, week, freeze):
    freeze("2026-12-07 12:30")
    d = ask(client, "I completed Learn AI")
    assert d["intent"] == "ACTIVITY_COMPLETE" and d["data"]["item"]["status"] == "completed"
    freeze("2026-12-07 15:00")
    d = ask(client, "mark HMIS project work as done")  # two HMIS sessions: the one running now (14-18) is chosen
    assert (d["data"]["item"]["start_time"], d["data"]["item"]["status"]) == ("14:00", "completed")
    changes = client.get(f"/api/v1/schedules/changes?item_id={d['data']['item']['id']}").get_json()["data"]
    assert changes[0]["source"] == "chat"


def test_complete_unscheduled_becomes_checkin(client, week, freeze):
    freeze("2026-12-03 12:05")
    d = ask(client, "I completed a Udemy course module on Flask")
    assert d["data"]["activity"]["category"] == "learning" and d["data"]["activity"]["start_time"] == "11:00"


# ---------- motivation, focus, learning

def test_motivation_and_focus(client, week, freeze):
    freeze("2026-12-07 10:30")
    d = ask(client, "Motivate me")
    assert d["intent"] == "MOTIVATION" and "Learn AI" not in reply(d) and "next task" not in reply(d)
    d = ask(client, "help me focus")
    assert d["intent"] == "FOCUS_HELP"
    assert reply(d).splitlines()[1] == "1. Select one task." and "Learn AI" not in reply(d)
    assert "Work for 25 minutes" in reply(d) and "5-minute break" in reply(d)


def test_learning_today_from_schedule_and_profile(client, week, named, freeze):
    freeze("2026-12-07 08:00")
    d = ask(client, "What should I learn today?")
    assert d["intent"] == "LEARNING_PROGRESS"
    assert [i["activity"] for i in d["data"]["planned_learning"]] == ["Learn AI", "AI problem-solving practice"]
    assert "Your learning interests: AI agents." in reply(d)


def test_learning_progress_honest_then_measured(client, week, freeze):
    freeze("2026-12-07 12:05")
    assert "No learning time has been recorded" in reply(ask(client, "show my learning progress"))
    ask(client, "I studied Python decorators in the last hour")  # keyword check-in -> learning
    freeze("2026-12-08 09:00")
    d = ask(client, "what did I learn yesterday?")
    assert "Python decorators" in reply(d) and d["data"]["date"] == "2026-12-07"
    d = ask(client, "show my learning progress")
    assert d["data"]["learning_minutes"] == 60


# ---------- unknown questions

def test_unknown_question_is_helpful_not_generic(client, week):
    d = ask(client, "what is the capital of France?")
    assert d["intent"] == "GENERAL_CHAT" and d["ai_fallback_used"] is True
    text = reply(d)
    assert "AI-generated answers are temporarily unavailable" in text and "dec 7 plan" in text


def test_no_openai_calls_needed(client, week, named):
    NoCreditsAI.calls = 0
    for q in ["hello", "what is my name?", "motivate me", "help me focus", "when am I free on dec 7?"]:
        ask(client, q)
    # every reply was produced; any attempted OpenAI call failed fast and was answered from data
    assert NoCreditsAI.calls <= 5

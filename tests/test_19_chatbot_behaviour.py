"""Batch C: chatbot behaviour regressions found in the audit.

- General, motivation and focus questions are answered as asked, never with schedule data.
- Bare "now / next / today / plan / schedule / summary" no longer force a schedule intent.
- Memory recall excludes the message being answered and can search by topic.
- Follow-ups, compound messages, confirmations and language detection edge cases.
Uses the same seeded world as test_16 (Monday 2026-12-07 10:30 IST, weekly schedule, profile, memory).
"""
from datetime import datetime

import pytest

from app.extensions import db
from app.models import ChatMessage, ChatSession
from app.services import ai_service, chat_service, intent_service
from app.utils.language import detect_language
from tests.conftest import FakeAI
from tests.test_16_chatbot_intelligence import MEMORY, SCHEDULE_LEAK, chat, text, world  # noqa: F401 (fixture)

# ------------------------------------------------------------------------------------------------
# 1. Classification table (deterministic keyword path + date handling)
# ------------------------------------------------------------------------------------------------
CLASSIFY = [
    # general knowledge / advice: never a schedule lookup
    ("What is the capital of France?", "GENERAL_CHAT"),
    ("Explain how photosynthesis works", "GENERAL_CHAT"),
    ("What's the next step in learning Python?", "GENERAL_CHAT"),
    ("Tomorrow is my exam, any tips?", "GENERAL_CHAT"),
    ("Is it going to rain today?", "GENERAL_CHAT"),
    ("What happened on 15 August 1947?", "GENERAL_CHAT"),
    ("What happened at 9 PM in the news?", "GENERAL_CHAT"),
    ("Tell me something interesting about space", "GENERAL_CHAT"),
    ("Give me a summary of World War 2", "GENERAL_CHAT"),
    ("Give me the summary of World War 2", "GENERAL_CHAT"),
    ("Show me the analysis of this dataset", "GENERAL_CHAT"),
    ("Check the report on climate change", "GENERAL_CHAT"),
    ("Show my weekly productivity", "PRODUCTIVITY_REPORT"),
    ("Show me the report", "PRODUCTIVITY_REPORT"),
    ("What should I do next?", "NEXT_ACTIVITY"),
    ("Am I free now?", "CURRENT_ACTIVITY"),
    ("Write a report on climate change", "GENERAL_CHAT"),
    ("What should I plan for my career?", "GENERAL_CHAT"),
    ("What is the schedule of the IPL final?", "GENERAL_CHAT"),
    ("This week I want to learn Docker, any advice?", "GENERAL_CHAT"),
    ("next week I'll travel, how should I pack?", "GENERAL_CHAT"),
    # motivation / concentration / productivity advice
    ("I can't concentrate on studying", "FOCUS_HELP"),
    ("How can I be more productive?", "FOCUS_HELP"),
    ("Give me productivity tips", "FOCUS_HELP"),
    ("Motivate me", "MOTIVATION"),
    ("I feel lazy today", "MOTIVATION"),
    ("right now I feel tired", "MOTIVATION"),
    # small talk
    ("Tell me something interesting", "SMALL_TALK"),
    # the user's own schedule (still recognised)
    ("What should I do now?", "CURRENT_ACTIVITY"),
    ("What am I doing right now?", "CURRENT_ACTIVITY"),
    ("ippo enna pannanum", "CURRENT_ACTIVITY"),
    ("What's next?", "NEXT_ACTIVITY"),
    ("What is my next task?", "NEXT_ACTIVITY"),
    ("What is my plan today?", "TODAY_PLAN"),
    ("Show my schedule", "TODAY_PLAN"),
    ("What do I have tomorrow?", "TODAY_PLAN"),
    ("my schedule for tomorrow", "TODAY_PLAN"),
    ("inniki enna plan", "TODAY_PLAN"),
    ("dec 7 plan", "TODAY_PLAN"),
    ("what is my plan this week", "WEEK_PLAN"),
    ("what at 1 PM?", "SCHEDULE_QUERY_TIME"),
    ("what do I have at 3 PM", "SCHEDULE_QUERY_TIME"),
    # reviews and reports
    ("How was my day?", "PRODUCTIVITY_REPORT"),
    ("Weekly review", "PRODUCTIVITY_REPORT"),
    ("How productive was I this week?", "PRODUCTIVITY_REPORT"),
    # memory
    ("What did I tell you about my exam?", "PERSONAL_MEMORY_QUERY"),
    # changes still recognised
    ("Move lunch to 1:30 PM", "SCHEDULE_UPDATE"),
    ("Cancel python learning today", "SCHEDULE_UPDATE"),
]


@pytest.mark.parametrize("message,intent", CLASSIFY, ids=[c[0][:40] for c in CLASSIFY])
def test_classification_audit_examples(app, message, intent):
    with app.app_context():
        got = intent_service.apply_date_reference(message, intent_service.keyword_classify(message))
    assert got["intent"] == intent, (message, got)


def test_review_period_detection(app):
    with app.app_context():
        assert intent_service.keyword_classify("Weekly review")["entities"]["period"] == "weekly"
        assert intent_service.keyword_classify("How was my day?")["entities"]["period"] == "daily"


def test_ai_supplied_invalid_times_are_dropped(app):
    clean = intent_service._sanitize({"intent": "SCHEDULE_QUERY_TIME",
                                      "entities": {"time": "25:99", "new_time": "7 PM", "start_time": "evening"}})
    assert "time" not in clean["entities"] and "start_time" not in clean["entities"]
    assert clean["entities"]["new_time"] == "19:00"


# ------------------------------------------------------------------------------------------------
# 2. End to end: no schedule in normal conversation
# ------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("message,intent", [
    ("What is the capital of France?", "GENERAL_CHAT"),
    ("Motivate me", "MOTIVATION"),
    ("I can't concentrate on studying", "FOCUS_HELP"),
    ("How can I be more productive?", "FOCUS_HELP"),
    ("Tell me a joke", "SMALL_TALK"),
    ("What's the next step in learning Python?", "GENERAL_CHAT"),
])
def test_normal_conversation_never_mentions_schedule(world, message, intent):
    d = chat(world, message)
    assert d["intent"] == intent
    assert not any(s in _without_capabilities(text(d)) for s in SCHEDULE_LEAK), text(d)


def _without_capabilities(reply: str) -> str:
    """The offline general answer lists fixed example commands (e.g. 'I completed Learn AI'); those
    are help text, not the user's schedule, so they are not counted as a leak."""
    from app.services.personal_assistant_service import OFFLINE_CAPABILITIES
    return reply.replace(OFFLINE_CAPABILITIES, "")


@pytest.fixture
def live_ai(world, monkeypatch):
    fake = FakeAI()
    monkeypatch.setattr(ai_service, "_instance", fake)
    return fake


def _prompt(fake):
    return [c for c in fake.calls if c[0] == "text"][-1][1]


@pytest.mark.parametrize("message,intent", [("I feel so unmotivated about my exams", "MOTIVATION"),
                                            ("Help me focus on my thesis", "FOCUS_HELP"),
                                            ("Tell me a joke about cats", "SMALL_TALK")])
def test_ai_answers_the_actual_question_not_a_template(world, live_ai, message, intent):
    live_ai.json_responses.append({"intent": intent, "confidence": 0.9, "entities": {}})
    d = chat(world, message)
    assert d["intent"] == intent and d["response_source"] == "ai"
    prompt = _prompt(live_ai)
    assert "verified facts from the database" not in prompt  # the template is not forced as "facts"
    assert "Answer the question the user actually asked" in prompt
    assert not any(s in prompt for s in SCHEDULE_LEAK)


def test_focus_timer_limitation_stays_a_fact(world, live_ai):
    live_ai.json_responses.append({"intent": "FOCUS_HELP", "confidence": 0.9, "entities": {}})
    chat(world, "Start a 25 minute focus timer")
    assert "no focus-timer feature" in _prompt(live_ai)


def test_general_followup_after_schedule_answer_is_not_a_schedule_query(world):
    sid = chat(world, "What is my plan on December 9?")["session_id"]
    d = chat(world, "What about afternoon?", sid)  # a real follow-up keeps the date
    assert d["intent"] == "TODAY_PLAN" and d["data"]["requested_date"] == "2026-12-09"
    d = chat(world, "And what about the history of Rome?", sid)
    assert d["intent"] == "GENERAL_CHAT"
    assert not any(s in _without_capabilities(text(d)) for s in SCHEDULE_LEAK)
    d = chat(world, "What about evening?", sid)  # context was reset by the unrelated question -> today
    assert d["intent"] == "TODAY_PLAN" and d["data"]["requested_date"] == "2026-12-07"


# ------------------------------------------------------------------------------------------------
# 3. Personal memory recall
# ------------------------------------------------------------------------------------------------
def test_recall_today_excludes_the_current_question(world):
    sid = chat(world, "My exam is on Friday")["session_id"]
    d = chat(world, "What did I tell you today?", sid)
    assert d["intent"] == "PERSONAL_MEMORY_QUERY"
    assert "My exam is on Friday" in text(d)
    assert "What did I tell you today?" not in text(d)


def test_recall_by_topic(world):
    sid = chat(world, "My exam is on Friday")["session_id"]
    chat(world, "I like filter coffee", sid)
    d = chat(world, "What did I tell you about my exam?", sid)
    assert "My exam is on Friday" in text(d) and "filter coffee" not in text(d)
    assert "What did I tell you about" not in text(d).split("\n", 1)[1]
    d = chat(world, "What did I tell you about skydiving?", sid)
    assert "couldn't find anything" in text(d)


def test_recall_is_per_user(world, app):
    chat(world, "My exam is on Friday")
    with app.app_context():
        from app.models import User
        db.session.add(User(name="Other"))
        db.session.commit()
    d = chat(world, "What did I tell you about my exam?", user="2")
    assert "My exam is on Friday" not in text(d)


def test_past_message_dates_are_labelled_in_ist(world, app):
    with app.app_context():
        s = ChatSession(user_id=1, title="old")
        db.session.add(s)
        db.session.flush()
        # 2026-12-05 20:00 UTC is 2026-12-06 01:30 in Asia/Kolkata
        db.session.add(ChatMessage(session_id=s.id, user_id=1, role="user", content="planning my kubernetes migration",
                                   created_at=datetime(2026, 12, 5, 20, 0)))
        db.session.commit()
        snippets = chat_service.relevant_past_messages(1, s.id + 1000, "kubernetes migration")
    assert snippets and snippets[0].startswith("[2026-12-06]")


# ------------------------------------------------------------------------------------------------
# 4. Confirmations, compound messages, language
# ------------------------------------------------------------------------------------------------
def test_yes_in_another_conversation_does_not_apply_a_pending_change(world):
    other_sid = chat(world, "Motivate me")["session_id"]  # an ongoing, unrelated conversation
    chat(world, "Add gym tomorrow at 7 PM")                # proposed in a different conversation
    other = chat(world, "yes", other_sid)
    assert other["intent"] != "CONFIRMATION"
    items = world.get("/api/v1/schedules?date=2026-12-08").get_json()["data"]["items"]
    assert not any(i["activity"] == "gym" for i in items)


def test_yes_starting_a_new_conversation_still_confirms(world):
    """Existing API behaviour: a client that sends no session_id can answer the latest question."""
    chat(world, "Add gym tomorrow at 7 PM")
    assert chat(world, "yes")["intent"] == "CONFIRMATION"
    items = world.get("/api/v1/schedules?date=2026-12-08").get_json()["data"]["items"]
    assert any(i["activity"] == "gym" for i in items)


def test_declining_forget_memory_says_memory_is_kept(world):
    sid = chat(world, "Forget that I prefer morning study")["session_id"]
    d = chat(world, "no", sid)
    assert "memory is kept" in text(d) and "schedule" not in text(d)
    assert len(world.get("/api/v1/memory/memories").get_json()["data"]) == 1


def test_ha_is_not_a_confirmation(world):
    sid = chat(world, "Add gym tomorrow at 7 PM")["session_id"]
    assert chat(world, "ha", sid)["intent"] != "CONFIRMATION"


def test_compound_with_two_changes_applies_only_one(world):
    d = chat(world, "Add gym tomorrow at 7 PM and then move lunch to 2 PM")
    parts = d["data"]["parts"]
    assert [p["intent"] for p in parts] == ["SCHEDULE_ADD", "SCHEDULE_UPDATE"]
    assert parts[1].get("skipped") is True and "separate message" in text(d)


@pytest.mark.parametrize("message,lang", [("Is LA nice ah", "en"), ("I bought a sari", "en"),
                                          ("pa da", "en"), ("seri da", "tanglish"), ("inniki enna plan", "tanglish"),
                                          ("ipo enna", "tanglish")])
def test_language_detection_false_positives(message, lang):
    assert detect_language(message) == lang

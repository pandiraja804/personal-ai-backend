"""Chatbot intelligence audit suite: intents, entities, database retrieval, context policy, follow-ups, offline.

Scenario (all with OpenAI behaving like an account with NO credits):
  now        = Monday 2026-12-07 10:30 Asia/Kolkata
  schedule   = Dec 7-13, each day: 09-10 HMIS project work, 11-12 Learn AI, 12-13 AI problem-solving practice,
               14-18 HMIS project work, 18-19 Dinner time
  profile    = name Kavitha, occupation Data analyst, learning interest "Machine learning"
  memory     = "I prefer morning study" (preference)
  goals      = Finish API module, Learn Python decorators
  check-in   = 09:00-10:00 "Worked on the HMIS reports module"

Each table row checks: message -> expected intent, text that MUST appear, and text that must NOT appear
(unrelated context injection). `response_source` proves no OpenAI dependency for supported intents.
"""
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy.exc import OperationalError

from app.services import ai_service, intent_service
from app.services.intent_rules import best_intent, normalize
from app.utils import datetime_utils
from app.utils.errors import AIServiceError
from tests.test_12_weekly_import import upload, weekly_workbook
from tests.test_13_chat_dates import NoCreditsAI

IST = ZoneInfo("Asia/Kolkata")
NAME, PROFESSION, MEMORY = "Kavitha", "Data analyst", "I prefer morning study"
# text that must never leak into answers that did not ask for it
SCHEDULE_LEAK = ("HMIS project work", "Learn AI", "Dinner time", "next task", "Next up")
MEMORY_LEAK = (MEMORY,)
NAME_LEAK = (NAME,)


@pytest.fixture
def world(client, monkeypatch, freeze):
    from tests.conftest import FakeAI
    fake = FakeAI()
    fake.available = False
    monkeypatch.setattr(ai_service, "_instance", fake)
    freeze("2026-12-03 08:00")
    doc = upload(client, weekly_workbook()).get_json()["data"]["id"]
    assert client.post(f"/api/v1/schedules/documents/{doc}/approve", json={}).status_code == 201
    client.put("/api/v1/memory/profile", json={"name": NAME, "occupation": PROFESSION,
                                               "learning_interests": ["Machine learning"]})
    client.post("/api/v1/memory/memories", json={"category": "preference", "content": MEMORY, "importance": 5})
    freeze("2026-12-07 10:30")
    client.post("/api/v1/activities/goals", json={"goals": ["Finish API module", "Learn Python decorators"]})
    client.post("/api/v1/activities/checkins", json={"response": "Worked on the HMIS reports module",
                                                     "start_time": "09:00"})
    monkeypatch.setattr(ai_service, "_instance", NoCreditsAI())
    return client


def chat(client, message, session_id=None, user="1"):
    body = {"message": message}
    if session_id:
        body["session_id"] = session_id
    r = client.post("/api/v1/chat/messages", json=body, headers={"X-User-Id": user})
    assert r.status_code == 201, (message, r.get_json())
    return r.get_json()["data"]


def text(d):
    return d["assistant_message"]["content"]


# =====================================================================================================
# 1. End-to-end table: message -> intent, required text, forbidden text (context injection), no AI needed
# =====================================================================================================
CASES = [
    # --- A. greeting & general conversation
    ("Hi", "GREETING", [f"Hi {NAME}!"], SCHEDULE_LEAK + MEMORY_LEAK),
    ("Hello", "GREETING", ["How can I help"], SCHEDULE_LEAK + MEMORY_LEAK),
    ("Good morning", "GREETING", [NAME], SCHEDULE_LEAK),
    ("Good evening!", "GREETING", [NAME], SCHEDULE_LEAK),
    ("How are you?", "SMALL_TALK", ["doing well"], SCHEDULE_LEAK + MEMORY_LEAK),
    ("What can you do?", "SMALL_TALK", ["Your schedule", "Support"], MEMORY_LEAK),
    ("Tell me a joke", "SMALL_TALK", [], SCHEDULE_LEAK + MEMORY_LEAK),
    ("Tell me something interesting", "SMALL_TALK", ["Fun fact"], SCHEDULE_LEAK),
    ("Let's talk", "SMALL_TALK", ["What's on your mind"], SCHEDULE_LEAK),
    ("How is my day going?", "SMALL_TALK", ["tracked 1h 0m", "0 of 5 planned activities"], MEMORY_LEAK),
    ("Thank you!", "SMALL_TALK", ["welcome"], SCHEDULE_LEAK),
    ("Vanakkam", "GREETING", ["Vanakkam"], SCHEDULE_LEAK),
    ("epdi irukka?", "SMALL_TALK", ["nalla"], SCHEDULE_LEAK),
    # --- B. profile
    ("What is my name?", "PROFILE_QUERY", [f"Your name is {NAME}."], SCHEDULE_LEAK + MEMORY_LEAK),
    ("Can you tell my name?", "PROFILE_QUERY", [f"Your name is {NAME}."], SCHEDULE_LEAK),
    ("Who am I?", "PROFILE_QUERY", [f"You are {NAME}."], SCHEDULE_LEAK + MEMORY_LEAK),
    ("What is my full name?", "PROFILE_QUERY", [NAME], SCHEDULE_LEAK),
    ("What is my job?", "PROFILE_QUERY", [PROFESSION], SCHEDULE_LEAK + NAME_LEAK),
    ("What is my profession?", "PROFILE_QUERY", [PROFESSION], SCHEDULE_LEAK),
    ("What do you know about my profile?", "PROFILE_QUERY", [NAME, PROFESSION], SCHEDULE_LEAK),
    ("En peru enna?", "PROFILE_QUERY", [NAME], SCHEDULE_LEAK),
    ("En name enna?", "PROFILE_QUERY", [NAME], SCHEDULE_LEAK),
    ("Naan yaaru?", "PROFILE_QUERY", [f"You are {NAME}."], SCHEDULE_LEAK),
    ("Enna pathi sollu", "PROFILE_QUERY", [PROFESSION], SCHEDULE_LEAK),
    ("hi what my name", "PROFILE_QUERY", [f"Your name is {NAME}."], SCHEDULE_LEAK),   # reported bug
    # --- C. motivation (no schedule!)
    ("Motivate me.", "MOTIVATION", [], SCHEDULE_LEAK + MEMORY_LEAK),
    ("Give me motivation", "MOTIVATION", [], SCHEDULE_LEAK + MEMORY_LEAK),
    ("Give me motivation.", "MOTIVATION", [], SCHEDULE_LEAK),
    ("I feel tired.", "MOTIVATION", ["break"], SCHEDULE_LEAK),
    ("Give me some energy", "MOTIVATION", [], SCHEDULE_LEAK),
    ("I don't feel like working", "MOTIVATION", [], SCHEDULE_LEAK),
    ("Encourage me", "MOTIVATION", [], SCHEDULE_LEAK),
    ("I need some positive thoughts", "MOTIVATION", [], SCHEDULE_LEAK),
    ("I am feeling low today", "MOTIVATION", [], SCHEDULE_LEAK),
    ("romba sorva irukku", "MOTIVATION", [], SCHEDULE_LEAK),
    # --- D. focus (no schedule, no fake timer)
    ("Help me focus", "FOCUS_HELP", ["25 minutes"], SCHEDULE_LEAK),
    ("I can't concentrate", "FOCUS_HELP", ["25 minutes"], SCHEDULE_LEAK),
    ("I am getting distracted", "FOCUS_HELP", [], SCHEDULE_LEAK),
    ("How can I improve concentration?", "FOCUS_HELP", [], SCHEDULE_LEAK),
    ("Give me a focus challenge", "FOCUS_HELP", ["Focus challenge"], SCHEDULE_LEAK),
    ("Start a 25-minute focus session", "FOCUS_HELP", ["can't start a timer"], SCHEDULE_LEAK + ("timer started",)),
    ("I keep checking my phone", "FOCUS_HELP", ["Do Not Disturb"], SCHEDULE_LEAK),
    # --- E. today
    ("What is my plan today?", "TODAY_PLAN", ["Monday, December 7, 2026", "Total: 5 activities."], NAME_LEAK + MEMORY_LEAK),
    ("Show my schedule", "TODAY_PLAN", ["Total: 5 activities."], MEMORY_LEAK),
    ("What am I doing today?", "TODAY_PLAN", ["Total: 5 activities."], MEMORY_LEAK),
    ("What is my evening plan?", "TODAY_PLAN", ["evening", "Dinner time", "Total: 2 activities."], ("Learn AI",)),
    ("What is my morning schedule?", "TODAY_PLAN", ["Learn AI", "Total: 2 activities."], ("Dinner time",)),
    ("What is my afternoon schedule?", "TODAY_PLAN", ["AI problem-solving practice", "Total: 2 activities."], ("Dinner",)),
    ("inniki enna plan", "TODAY_PLAN", ["Total: 5 activities."], MEMORY_LEAK),
    ("wat is my shedule tdy", "TODAY_PLAN", ["Total: 5 activities."], ()),                # spelling mistakes
    # --- F. tomorrow
    ("What is my plan tomorrow?", "TODAY_PLAN", ["tomorrow", "Tuesday, December 8, 2026", "Total: 5"], MEMORY_LEAK),
    ("Tomorrow morning schedule?", "TODAY_PLAN", ["morning", "Total: 2 activities."], ("Dinner",)),
    ("What am I doing tomorrow afternoon?", "TODAY_PLAN", ["afternoon", "Total: 2 activities."], ("Dinner",)),
    ("Show tomorrow's activities", "TODAY_PLAN", ["Tuesday, December 8, 2026"], ()),
    ("tmrw plan?", "TODAY_PLAN", ["Tuesday, December 8, 2026"], ()),
    ("naalaiku madhiyam enna plan", "TODAY_PLAN", ["afternoon", "Total: 2"], ()),
    # --- G. specific dates
    ("What is my plan on December 7?", "TODAY_PLAN", ["Total: 5 activities."], ()),
    ("Show my December 10 schedule", "TODAY_PLAN", ["Thursday, December 10, 2026", "Total: 5"], ()),
    ("What am I doing next Monday?", "TODAY_PLAN", ["December 14, 2026", "no activities"], ()),
    ("December 7 afternoon plan?", "TODAY_PLAN", ["afternoon", "Total: 2 activities."], ()),
    ("What was my plan yesterday?", "TODAY_PLAN", ["Sunday, December 6, 2026", "no activities"], ()),
    ("dec 13 evening plan", "TODAY_PLAN", ["Sunday, December 13, 2026", "Dinner time"], ()),
    ("டிசம்பர் 8 என்ன திட்டம்?", "TODAY_PLAN", ["December 8, 2026"], ()),
    # --- H. time ranges
    ("What am I doing between 2 PM and 5 PM?", "TODAY_PLAN", ["HMIS project work", "Total: 1 activity."], ("Dinner",)),
    ("Show my evening activities tomorrow", "TODAY_PLAN", ["December 8", "Dinner time"], ("Learn AI",)),
    ("dec 9 night plan", "TODAY_PLAN", ["no activities"], ()),
    ("plan from 11 am to 1 pm", "TODAY_PLAN", ["Learn AI", "AI problem-solving practice"], ("Dinner",)),
    # --- I. now / next
    ("What should I do next?", "NEXT_ACTIVITY", ["Learn AI", "11:00 AM"], NAME_LEAK + MEMORY_LEAK),
    ("What's my next task?", "NEXT_ACTIVITY", ["Learn AI"], MEMORY_LEAK),
    ("What is my upcoming activity?", "NEXT_ACTIVITY", ["Learn AI"], ()),
    ("Am I free now?", "CURRENT_ACTIVITY", ["Nothing is scheduled right now", "Learn AI"], MEMORY_LEAK),
    ("What am I doing right now?", "CURRENT_ACTIVITY", ["Nothing is scheduled right now"], ()),
    ("ippo enna pannanum", "CURRENT_ACTIVITY", ["Learn AI"], ()),
    # --- J. free time
    ("When am I free today?", "FREE_TIME", ["10:30 AM – 11:00 AM", "01:00 PM – 02:00 PM"], MEMORY_LEAK),
    ("Do I have free time tomorrow?", "FREE_TIME", ["December 8", "10:00 AM – 11:00 AM"], ()),
    ("Find a free slot", "FREE_TIME", ["Free time"], ()),
    ("When can I study?", "FREE_TIME", ["Free time"], ()),
    ("Can I schedule gym at 6 PM?", "FREE_TIME", ["No", "Dinner time"], ()),
    ("Can I schedule gym at 7 PM?", "FREE_TIME", ["Yes", "is free"], ()),
    # --- K. activity tracker
    ("What did I complete today?", "TRACKER_QUERY", ["HMIS reports module"], ("Learn AI",)),
    ("How many hours did I track?", "TRACKER_QUERY", ["You tracked 1h 0m"], ()),
    ("What activities are pending?", "TRACKER_QUERY", ["Learn AI", "Dinner time"], ("09:00 AM – 10:00 AM",)),
    ("Did I miss any check-ins?", "TRACKER_QUERY", ["No missed check-ins today."], ()),  # 10-11 not over at 10:30
    ("Show my completed activities", "TRACKER_QUERY", ["HMIS reports module"], ()),
    # --- L. goals (questions never create goals)
    ("What are my goals today?", "DAILY_GOALS", ["Finish API module", "0 of 2 achieved"], SCHEDULE_LEAK),
    ("Show my pending goals", "DAILY_GOALS", ["Learn Python decorators"], ()),
    ("Did I complete my goals?", "DAILY_GOALS", ["0 of 2 achieved"], ()),
    # --- M. productivity
    ("How productive was I today?", "PRODUCTIVITY_REPORT", ["productive 1h 0m"], MEMORY_LEAK),
    ("Show my weekly productivity", "PRODUCTIVITY_REPORT", ["weekly"], ()),
    ("What is my focus score?", "PRODUCTIVITY_REPORT", ["Focus ratio", "today 100.0%"], ()),
    ("Compare this week with last week", "PRODUCTIVITY_REPORT", ["This week", "Last week"], ()),
    ("What are my productivity trends?", "PRODUCTIVITY_REPORT", ["enough tracked data"], ()),
    ("Where am I wasting time?", "PRODUCTIVITY_REPORT", ["not counted as wasted time"], ()),
    # --- N. memory
    ("What do you remember about me?", "PERSONAL_MEMORY_QUERY", [MEMORY], SCHEDULE_LEAK),
    ("Remember that I like green tea", "MEMORY_SAVE", ["I like green tea"], SCHEDULE_LEAK),
    ("Do you remember my learning goals?", "PERSONAL_MEMORY_QUERY", ["Machine learning"], SCHEDULE_LEAK),
    ("What did I tell you yesterday?", "PERSONAL_MEMORY_QUERY", ["don't have any messages"], SCHEDULE_LEAK),
    ("Forget that I prefer morning study", "MEMORY_FORGET", ["Should I forget", MEMORY], ()),
    # --- O. learning
    ("What am I learning?", "LEARNING_PROGRESS", ["Learn AI", "Machine learning"], MEMORY_LEAK),
    ("Show my learning progress", "LEARNING_PROGRESS", ["No learning time has been recorded"], ()),
    ("What topics have I completed?", "LEARNING_PROGRESS", ["No learning sessions are marked completed"], ()),
    ("What should I learn next?", "LEARNING_PROGRESS", ["Machine learning"], ()),
    ("How much time did I spend learning?", "LEARNING_PROGRESS", ["No learning time"], ()),
    ("Give me a study plan", "LEARNING_PROGRESS", ["suggestion", "Machine learning"], ()),
    # --- P. schedule changes (proposals only; nothing saved without "yes")
    ("Add gym tomorrow at 6 PM", "SCHEDULE_ADD", ["Shall I add it?", "'gym'", "Tuesday, December 8, 2026"], ()),
    ("Move lunch to 1:30 PM", "SCHEDULE_UPDATE", ["couldn't find"], ()),
    ("Move dinner time to 8 PM", "SCHEDULE_UPDATE", ["Shall I apply", "Dinner time"], ()),
    ("Cancel my evening activity", "SCHEDULE_UPDATE", [], ()),
    ("Change my study time", "SCHEDULE_UPDATE", ["couldn't find"], ()),
    ("Add a new activity on December 10", "SCHEDULE_ADD", ["I need"], ()),
    # --- Q. app help
    ("How does my Activity Tracker work?", "APP_HELP", ["9 AM and 9 PM", "Missed Check-ins"], NAME_LEAK),
    ("What is Productivity?", "APP_HELP", ["adherence"], ()),
    ("How do I upload my schedule?", "APP_HELP", ["My Schedule", "Approve"], ()),
    ("What can Personal Memory do?", "APP_HELP", ["save it there automatically", "questions and casual chat are not saved"], ()),
    ("Explain the Schedule Assistant.", "APP_HELP", ["confirm"], ()),
    ("How do I change my settings?", "APP_HELP", ["Settings"], ()),
    # --- R. general knowledge (needs AI -> honest offline reply)
    ("Explain machine learning", "GENERAL_CHAT", ["temporarily unavailable"], ()),
    ("What is Angular?", "GENERAL_CHAT", ["temporarily unavailable"], ()),
    ("Help me write an email", "GENERAL_CHAT", ["temporarily unavailable"], ()),
]

RULE_ANSWER = {"GREETING", "SMALL_TALK", "MOTIVATION", "FOCUS_HELP", "APP_HELP"}


@pytest.mark.parametrize("message,intent,must,must_not", CASES, ids=[c[0][:40] for c in CASES])
def test_chatbot_case(world, message, intent, must, must_not):
    d = chat(world, message)
    reply = text(d)
    assert d["intent"] == intent, f"{message!r}: expected {intent}, got {d['intent']} -> {reply!r}"
    for s in must:
        assert s in reply, f"{message!r}: missing {s!r} in {reply!r}"
    for s in must_not:
        assert s not in reply, f"{message!r}: unrelated {s!r} injected into {reply!r}"
    # OpenAI dependency: supported intents answer from data/rules; only general knowledge is limited
    expected_source = ("offline_limited" if intent == "GENERAL_CHAT"
                       else "rules" if intent in RULE_ANSWER else "database")
    assert d["response_source"] == expected_source, (message, d["response_source"])


# =====================================================================================================
# 2. Classification-only table (fast): variations, spelling mistakes, Tamil/Tanglish, sentence structures
# =====================================================================================================
CLASSIFY = [
    ("Do you know my name?", "PROFILE_QUERY"), ("tell me my name pls", "PROFILE_QUERY"),
    ("unakku en name theriyuma", "PROFILE_QUERY"), ("என் பெயர் என்ன?", "PROFILE_QUERY"),
    ("motivte me", "MOTIVATION"), ("i'm so exhausted", "MOTIVATION"), ("cheer me up", "MOTIVATION"),
    ("foucs tips", "FOCUS_HELP"), ("pomodoro", "FOCUS_HELP"), ("kavanam illa", "FOCUS_HELP"),
    ("whats nxt", "NEXT_ACTIVITY"), ("adutha task enna", "NEXT_ACTIVITY"), ("upcoming activity?", "NEXT_ACTIVITY"),
    ("tommorow schedule", "TOMORROW_PLAN"), ("my shedule", "TODAY_PLAN"), ("agenda for today", "TODAY_PLAN"),
    ("weekly plan please", "WEEK_PLAN"), ("this week schedule", "WEEK_PLAN"),
    ("free slots tomorrow?", "FREE_TIME"), ("ooyvu eppo", "FREE_TIME"), ("gaps in my schedule", "FREE_TIME"),
    ("hours tracked today", "TRACKER_QUERY"), ("missed check-ins?", "TRACKER_QUERY"),
    ("add a goal: read 20 pages", "DAILY_GOALS"), ("mark my learning goal as completed", "DAILY_GOALS"),
    ("productivity report", "PRODUCTIVITY_REPORT"), ("focus ratio this week", "PRODUCTIVITY_REPORT"),
    ("what do you remember", "PERSONAL_MEMORY_QUERY"), ("keep in mind that I work remotely", "MEMORY_SAVE"),
    ("forget about my coffee preference", "MEMORY_FORGET"), ("enna padikkanum", "LEARNING_PROGRESS"),
    ("study plan for tomorrow", "LEARNING_PROGRESS"), ("please add yoga at 7 am", "SCHEDULE_ADD"),
    ("reschedule python learning to 4 pm", "SCHEDULE_UPDATE"), ("lunch 1:30 ku maathu", "SCHEDULE_UPDATE"),
    ("I finished Learn AI", "ACTIVITY_COMPLETE"), ("Learn AI mudichiten", "ACTIVITY_COMPLETE"),
    ("I worked on the chatbot for two hours", "ACTIVITY_CHECKIN"), ("padichen python", "ACTIVITY_CHECKIN"),
    ("how does the dashboard work", "APP_HELP"), ("thanks a lot", "SMALL_TALK"), ("bye", "SMALL_TALK"),
    ("what is the capital of france", "GENERAL_CHAT"), ("write a poem", "GENERAL_CHAT"),
    ("My name is Arun", "GENERAL_CHAT"),
]


@pytest.mark.parametrize("message,intent", CLASSIFY, ids=[c[0][:40] for c in CLASSIFY])
def test_classification(message, intent):
    got = intent_service.keyword_classify(message)["intent"]
    assert got == intent, (message, got)


def test_normalization_fixes_common_spelling():
    assert normalize("wat is my shedule tmrw") == "what is my schedule tomorrow"
    assert best_intent("plz motivte me")[0] == "MOTIVATION"


# =====================================================================================================
# 3. Conversation context & follow-ups
# =====================================================================================================

def test_followup_date_then_periods_then_unrelated(world):
    d = chat(world, "What is my plan on December 9?")
    sid = d["session_id"]
    assert d["data"]["requested_date"] == "2026-12-09" and len(d["data"]["schedule"]["items"]) == 5
    d = chat(world, "What about afternoon?", sid)
    assert d["intent"] == "TODAY_PLAN" and d["data"]["requested_date"] == "2026-12-09"
    assert [i["activity"] for i in d["data"]["schedule"]["items"]] == ["AI problem-solving practice", "HMIS project work"]
    assert d["assistant_message"]["metadata"]["followup"] is True
    d = chat(world, "What about evening?", sid)
    assert d["data"]["requested_date"] == "2026-12-09" and d["data"]["time_window"]["name"] == "evening"
    d = chat(world, "Motivate me.", sid)
    assert d["intent"] == "MOTIVATION" and not any(s in text(d) for s in SCHEDULE_LEAK)
    d = chat(world, "What is my evening plan?", sid)  # a full new question -> today, not Dec 9
    assert d["data"]["requested_date"] == "2026-12-07"


def test_followup_change_only_date_keeps_period(world):
    sid = chat(world, "What is my afternoon schedule?")["session_id"]
    d = chat(world, "What about tomorrow?", sid)
    assert d["data"]["requested_date"] == "2026-12-08" and d["data"]["time_window"]["name"] == "afternoon"


def test_followup_after_that(world):
    d = chat(world, "What is my next activity?")
    sid = d["session_id"]
    assert d["data"]["next"][0]["activity"] == "Learn AI"
    d = chat(world, "Is there anything after that?", sid)
    assert d["intent"] == "NEXT_ACTIVITY" and "AI problem-solving practice" in text(d)
    d = chat(world, "And after that?", sid)
    assert "HMIS project work" in text(d)


def test_followup_after_that_when_previous_answer_was_empty(world):
    """Live-found bug: after "no activities ... evening", "anything after that?" must continue from that period."""
    sid = chat(world, "What is my plan on December 6?")["session_id"]       # Sunday before the schedule: empty
    d = chat(world, "Is there anything after that?", sid)
    assert d["intent"] == "NEXT_ACTIVITY"
    assert "HMIS project work" in text(d) and "December 7, 2026" in text(d)


def test_tracked_hours_breakdown_adds_up(world, freeze):
    """Live-found bug: unclassified hours were missing from the breakdown, so the parts didn't add up."""
    freeze("2026-12-07 12:05")
    world.post("/api/v1/activities/checkins", json={"response": "hmm", "start_time": "10:00"})  # unclassified
    reply = text(chat(world, "How many hours did I track?"))
    assert "You tracked 2h 0m today" in reply and "productive 1h 0m" in reply and "unclassified 1h 0m" in reply


def test_followup_on_free_time(world):
    sid = chat(world, "When am I free tomorrow?")["session_id"]
    d = chat(world, "What about evening?", sid)
    assert d["intent"] == "FREE_TIME" and d["data"]["date"] == "2026-12-08"
    assert d["data"]["free_slots"] == [{"start": "19:00", "end": "21:00"}]


def test_context_isolated_between_conversations(world):
    chat(world, "What is my plan on December 10?")          # session A
    d = chat(world, "What about afternoon?")                  # new session B: no inherited date
    assert d["data"]["requested_date"] == "2026-12-07"


def test_context_not_shared_between_users(world, app):
    from app.extensions import db
    from app.models import User
    with app.app_context():
        db.session.add(User(id=2, name="Other"))
        db.session.commit()
    sid = chat(world, "What is my plan on December 10?")["session_id"]
    r = world.post("/api/v1/chat/messages", json={"message": "What about afternoon?", "session_id": sid},
                   headers={"X-User-Id": "2"})
    assert r.status_code == 404  # user 2 cannot continue (or read) user 1's conversation


def test_compound_message_answers_both_parts(world):
    d = chat(world, "Tell me something funny to cheer me up, then remind me what is next on my schedule.")
    assert [p["intent"] for p in d["data"]["parts"]] == ["SMALL_TALK", "NEXT_ACTIVITY"]
    assert "Learn AI" in text(d) and len(text(d).split("\n\n")) >= 2


# =====================================================================================================
# 4. Database retrieval rules
# =====================================================================================================

def test_user_isolation_for_every_data_intent(world, app):
    from app.extensions import db
    from app.models import User
    with app.app_context():
        db.session.add(User(id=2, name="Default User"))
        db.session.commit()
    for q in ["What is my plan today?", "What is my name?", "What do you remember about me?",
              "What are my goals today?", "What did I complete today?", "When am I free today?"]:
        reply = text(chat(world, q, user="2"))
        for leak in ("HMIS", NAME, MEMORY, "Finish API module", "HMIS reports module"):
            assert leak not in reply, (q, reply)


def test_completed_activity_never_next(world, freeze):
    freeze("2026-12-07 10:30")
    chat(world, "mark Learn AI as done")
    d = chat(world, "What should I do next?")
    assert d["data"]["next"][0]["activity"] == "AI problem-solving practice"


def test_multiple_plans_and_inactive_plan_hidden(world):
    world.post("/api/v1/schedules/items", json={"date": "2026-12-07", "start_time": "20:00", "end_time": "21:00",
                                                "activity": "Evening walk"})  # second (manual) plan
    d = chat(world, "dec 7 night plan")
    assert "no activities" in text(d)
    d = chat(world, "What is my evening plan?")
    assert "Evening walk" in text(d) and "Total: 3 activities." in text(d)
    plan = next(p for p in world.get("/api/v1/schedules/plans").get_json()["data"] if p["source"] == "manual")
    world.patch(f"/api/v1/schedules/plans/{plan['id']}", json={"is_active": False})
    assert "Evening walk" not in text(chat(world, "What is my evening plan?"))


def test_duplicate_entries_not_double_listed(world):
    r = world.post("/api/v1/schedules/items", json={"date": "2026-12-07", "start_time": "11:00", "end_time": "12:00",
                                                    "activity": "Learn AI"})
    assert r.status_code == 409  # duplicate prevented at the source
    assert "Total: 5 activities." in text(chat(world, "What is my plan today?"))


def test_timezone_boundary_midnight(world, freeze):
    freeze("2026-12-07 23:59")
    assert chat(world, "What is my plan tomorrow?")["data"]["requested_date"] == "2026-12-08"
    freeze("2026-12-08 00:01")
    assert chat(world, "What is my plan today?")["data"]["requested_date"] == "2026-12-08"


def test_empty_schedule_is_honest(world):
    d = chat(world, "What is my plan on December 25?")
    assert text(d) == "You have no activities scheduled for Friday, December 25, 2026."


def test_questions_never_create_goals(world):
    for q in ["What are my goals today?", "Show my pending goals", "Did I complete my goals?"]:
        chat(world, q)
    assert len(world.get("/api/v1/activities/goals").get_json()["data"]) == 2


def test_goal_add_and_complete(world):
    chat(world, "Add a goal: review pull requests")
    assert len(world.get("/api/v1/activities/goals").get_json()["data"]) == 3
    d = chat(world, "Mark my learning goal as completed")
    assert "Learn Python decorators" in text(d) and d["data"]["goal"]["status"] == "achieved"


def test_multi_hour_checkin(world, freeze):
    freeze("2026-12-07 13:05")
    d = chat(world, "I worked on the chatbot for two hours")
    assert [a["start_time"] for a in d["data"]["activities"]] == ["11:00", "12:00"]


def test_forget_memory_requires_confirmation(world):
    d = chat(world, "Forget that I prefer morning study")
    sid = d["session_id"]
    assert len(world.get("/api/v1/memory/memories").get_json()["data"]) == 1  # not yet
    chat(world, "yes", sid)
    assert world.get("/api/v1/memory/memories").get_json()["data"] == []
    hidden = world.get("/api/v1/memory/memories?include_inactive=true").get_json()["data"]
    assert hidden[0]["content"] == MEMORY and hidden[0]["is_active"] is False  # hidden, not erased


def test_schedule_add_confirm_and_cancel_evening(world):
    sid = chat(world, "Add gym tomorrow at 7 PM")["session_id"]
    assert "Added!" in text(chat(world, "yes", sid))
    items = world.get("/api/v1/schedules?date=2026-12-08").get_json()["data"]["items"]
    assert any(i["activity"] == "gym" and i["start_time"] == "19:00" for i in items)
    d = chat(world, "Cancel my evening activity", sid)  # Dec 7 evening: HMIS (14-18) + Dinner -> ambiguous
    assert d["data"]["status"] == "ambiguous"


# =====================================================================================================
# 5. Offline / failure modes
# =====================================================================================================

def test_openai_timeout_supported_intent_still_answers(world, monkeypatch):
    class TimeoutAI(NoCreditsAI):
        def chat_text(self, *a, **k):
            raise AIServiceError("AI service timed out.", status=504)
        def is_available(self):
            return True
        chat_json = chat_text
    monkeypatch.setattr(ai_service, "_instance", TimeoutAI())
    d = chat(world, "What is my plan today?")
    assert d["response_source"] == "database" and d["ai_fallback_used"] is True and "Total: 5" in text(d)
    d = chat(world, "Explain machine learning")
    assert d["response_source"] == "offline_limited"


def test_ai_used_when_available_is_labelled_ai(world, monkeypatch):
    from tests.conftest import FakeAI
    fake = FakeAI()
    fake.json_responses.append({"intent": "GENERAL_CHAT", "entities": {}})
    fake.text_responses.append("Machine learning is a way for computers to learn patterns from data.")
    monkeypatch.setattr(ai_service, "_instance", fake)
    d = chat(world, "Explain machine learning")
    assert d["response_source"] == "ai" and d["ai_fallback_used"] is False
    assert MEMORY not in fake.calls[-1][1]  # unrelated memory not injected into the AI prompt


def test_database_unavailable_gives_clear_503(world, monkeypatch):
    from app.services import intent_service as isvc

    def down(*a, **k):
        raise OperationalError("SELECT 1", {}, Exception("MySQL server has gone away"))

    monkeypatch.setattr(isvc, "classify", down)
    r = world.post("/api/v1/chat/messages", json={"message": "What is my plan today?"})
    assert r.status_code == 503 and r.get_json()["error"]["code"] == "DB_UNAVAILABLE"
    assert "gone away" not in r.get_data(as_text=True)  # no internal details leaked


def test_missing_session_returns_clear_404(world):
    r = world.post("/api/v1/chat/messages", json={"message": "hi", "session_id": 99999})
    assert r.status_code == 404 and "not found" in r.get_json()["error"]["message"]

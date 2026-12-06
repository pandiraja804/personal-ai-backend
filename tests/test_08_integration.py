"""Step 11 – all six modules working together through the central chatbot."""
from tests.test_03_schedule import upload_and_approve

DAY = "2026-12-03"


def say(client, fake_ai, message, intent, entities=None, sid=None, reply="ok"):
    if intent:
        fake_ai.json_responses.append({"intent": intent, "confidence": 0.9, "entities": entities or {}})
    body = {"message": message}
    if sid:
        body["session_id"] = sid
    r = client.post("/api/v1/chat/messages", json=body)
    assert r.status_code == 201, r.get_json()
    return r.get_json()["data"]


def prompt(fake_ai):
    return [c for c in fake_ai.calls if c[0] == "text"][-1][1]


def test_full_day_through_chat(client, fake_ai, freeze):
    freeze(f"{DAY} 08:50")
    upload_and_approve(client)  # Module 2
    client.post("/api/v1/memory/memories", json={"category": "goal", "content": "Become a Python AI engineer",
                                                 "importance": 5})  # Module 6

    # 9 AM goals (Module 3)
    freeze(f"{DAY} 09:02")
    d = say(client, fake_ai, "My goals today: finish API integration and learn Python decorators", "DAILY_GOALS",
            {"goals": ["Finish API integration", "Learn Python decorators"]})
    sid = d["session_id"]
    assert len(d["data"]["goals"]) == 2

    # schedule question (Module 4) - context includes goals + memory (Module 6)
    d = say(client, fake_ai, "What should I do now?", "CURRENT_ACTIVITY", sid=sid)
    assert d["data"]["current"][0]["activity"] == "Angular Development"
    sp = prompt(fake_ai)
    # strict context policy: a "what now" answer gets its own schedule facts, not goals or memories
    assert "Today's goals" not in sp and "Become a Python AI engineer" not in sp

    # hourly check-in via chat (Module 3), with plan matching
    freeze(f"{DAY} 10:03")
    fake_ai.json_responses.append({"intent": "ACTIVITY_CHECKIN", "entities": {"checkin_text": "Built Angular forms"}})
    fake_ai.json_responses.append({"category": "productive_work", "description": "Angular forms", "confidence": 0.9,
                                   "matches_plan": True})
    r = client.post("/api/v1/chat/messages", json={"message": "Built Angular forms", "session_id": sid})
    act = r.get_json()["data"]["data"]["activity"]
    assert (act["start_time"], act["category"], act["matches_plan"]) == ("09:00", "productive_work", True)

    # schedule change through chat + confirm (Module 4 / 2 versioning)
    d = say(client, fake_ai, "Today lunch time 1:30 PM ku change pannu", "SCHEDULE_UPDATE",
            {"activity": "lunch", "new_start_time": "13:30"}, sid)
    assert d["data"]["status"] == "pending_confirmation"
    say(client, fake_ai, "yes", None, sid=sid)
    lunch = [i for i in client.get("/api/v1/schedules/today").get_json()["data"]["items"] if i["activity"] == "Lunch"][0]
    assert lunch["start_time"] == "13:30" and lunch["original"]["start_time"] == "13:00"

    # skipped check-ins later get marked missed; distraction check-in at 14:00
    freeze(f"{DAY} 15:05")
    fake_ai.json_responses.append({"intent": "ACTIVITY_CHECKIN", "entities": {"time": "14:00"}})
    fake_ai.json_responses.append({"category": "distraction", "description": "Scrolled social media",
                                   "confidence": 0.8, "matches_plan": False})
    client.post("/api/v1/chat/messages", json={"message": "From 2 to 3 I was scrolling Instagram", "session_id": sid})

    # explicit memory save (Module 6)
    say(client, fake_ai, "Remember that I focus best before lunch", "MEMORY_SAVE",
        {"memory_text": "I focus best before lunch", "memory_category": "preference"}, sid)

    # productivity report via chat (Module 5)
    from app.services import activity_service
    from datetime import date, time
    with client.application.app_context():
        activity_service.mark_missed(1, date(2026, 12, 3), time(15))
    d = say(client, fake_ai, "How productive was I today?", "PRODUCTIVITY_REPORT", {"period": "daily"}, sid)
    m = d["data"]["measured"]
    assert m["minutes"]["productive_work"] == 60 and m["minutes"]["distraction"] == 60
    assert m["missed_checkins"] == 4  # 10-11, 11-12, 12-13, 13-14 -> unknown, not wasted
    assert "not wasted" in prompt(fake_ai)

    # motivation (Module 1) aware of context
    say(client, fake_ai, "I feel lazy, motivate me", "MOTIVATION", sid=sid)
    sp = prompt(fake_ai)
    assert "encouragement" in sp.lower()
    assert "Today's schedule" not in sp and "Become a Python AI engineer" not in sp  # nothing unrelated injected

    # whole conversation persisted (Module 1)
    msgs = client.get(f"/api/v1/chat/sessions/{sid}/messages").get_json()
    assert msgs["meta"]["total"] == 18
    intents = {m["intent"] for m in msgs["data"] if m["role"] == "assistant"}
    assert {"DAILY_GOALS", "CURRENT_ACTIVITY", "ACTIVITY_CHECKIN", "SCHEDULE_UPDATE", "CONFIRMATION",
            "MEMORY_SAVE", "PRODUCTIVITY_REPORT", "MOTIVATION"} <= intents


def test_chat_checkin_uses_latest_pending_slot(client, fake_ai, freeze):
    freeze(f"{DAY} 12:10")
    fake_ai.json_responses += [{"intent": "ACTIVITY_CHECKIN", "entities": {}},
                               {"category": "learning", "description": "x", "confidence": 0.9}]
    d = say(client, fake_ai, "I studied Flask blueprints", None)
    assert d["data"]["activity"]["start_time"] == "11:00"


def test_chat_duplicate_checkin_is_friendly(client, fake_ai, freeze):
    freeze(f"{DAY} 10:10")
    fake_ai.json_responses += [{"intent": "ACTIVITY_CHECKIN", "entities": {"time": "09:00"}},
                               {"category": "learning", "confidence": 0.9}]
    say(client, fake_ai, "Studied", None)
    d = say(client, fake_ai, "Studied again", "ACTIVITY_CHECKIN", {"time": "09:00"})
    assert "activity_id" in d["data"]

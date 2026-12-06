"""Module 4 – AI Schedule Assistant (chat + REST), using spec example conversations."""
import pytest

from app.utils.errors import AIServiceError
from tests.test_03_schedule import upload_and_approve

DAY = "2026-12-03"


def chat(client, message, session_id=None):
    body = {"message": message}
    if session_id:
        body["session_id"] = session_id
    r = client.post("/api/v1/chat/messages", json=body)
    assert r.status_code == 201, r.get_json()
    return r.get_json()["data"]


def facts_sent(fake_ai):
    return [c for c in fake_ai.calls if c[0] == "text"][-1][1]


@pytest.fixture
def schedule(client, freeze):
    freeze(f"{DAY} 08:00")
    upload_and_approve(client)


def test_spec_example_ippo_1pm(client, fake_ai, schedule, freeze):
    freeze(f"{DAY} 13:02")
    fake_ai.json_responses.append({"intent": "SCHEDULE_QUERY_TIME", "entities": {"time": "13:00"}})
    fake_ai.text_responses.append("Your uploaded schedule says 1 PM to 2 PM is lunch time. Go and have your lunch!")
    d = chat(client, "Ippo 1 PM. Enna pannanum?")
    assert d["intent"] == "SCHEDULE_QUERY_TIME" and d["language"] == "tanglish"
    assert "Lunch (1:00 PM to 2:00 PM)" in facts_sent(fake_ai)
    assert "Tanglish" in facts_sent(fake_ai)
    assert d["data"]["items"][0]["activity"] == "Lunch"


def test_today_plan_has_timing_tags(client, fake_ai, schedule, freeze):
    freeze(f"{DAY} 10:30")
    fake_ai.json_responses.append({"intent": "TODAY_PLAN", "entities": {}})
    d = chat(client, "What is my plan today?")
    facts = facts_sent(fake_ai)
    assert "Angular Development [past]" in facts and "API Integration [current]" in facts
    assert "Python Learning [upcoming]" in facts


def test_current_and_next(client, fake_ai, schedule, freeze):
    freeze(f"{DAY} 11:15")
    fake_ai.json_responses += [{"intent": "CURRENT_ACTIVITY", "entities": {}},
                               {"intent": "NEXT_ACTIVITY", "entities": {}}]
    d = chat(client, "What should I do now?")
    assert d["data"]["current"][0]["activity"] == "Testing"
    d = chat(client, "What is my next task?")
    assert d["data"]["next"][0]["activity"] == "Lunch"


def test_no_schedule_is_reported_not_invented(client, fake_ai, freeze):
    freeze(f"{DAY} 10:00")
    fake_ai.json_responses.append({"intent": "TOMORROW_PLAN", "entities": {}})
    chat(client, "What is my plan tomorrow?")
    assert "NO ACTIVITIES FOUND" in facts_sent(fake_ai) and "Do NOT invent" in facts_sent(fake_ai)


def test_fallback_reply_when_ai_down_uses_db_facts(client, fake_ai, schedule, freeze):
    freeze(f"{DAY} 13:10")
    fake_ai.json_responses.append(AIServiceError("down"))
    fake_ai.text_responses.append(AIServiceError("down"))
    d = chat(client, "What am I supposed to do at 1 PM?")
    assert d["ai_fallback_used"] is True
    assert "Lunch" in d["assistant_message"]["content"]


def test_week_plan(client, fake_ai, schedule, freeze):
    freeze(f"{DAY} 10:00")
    fake_ai.json_responses.append({"intent": "WEEK_PLAN", "entities": {}})
    d = chat(client, "What is my schedule for this week?")
    assert len(d["data"]["week"]["items"]) == 5


# ---------- schedule change via chat (spec example)

def test_spec_example_lunch_change_with_confirmation(client, fake_ai, schedule, freeze):
    freeze(f"{DAY} 10:00")
    fake_ai.json_responses.append({"intent": "SCHEDULE_UPDATE", "entities": {
        "activity": "lunch", "date": DAY, "new_start_time": "13:30", "reason": "Requested via chat"}})
    d = chat(client, "Today lunch time 1:30 PM ku change pannu.")
    sid = d["session_id"]
    assert d["data"]["status"] == "pending_confirmation"
    assert "Python Learning" in d["data"]["warnings"][0]
    # not applied yet
    today = client.get("/api/v1/schedules/today").get_json()["data"]["items"]
    assert next(i for i in today if i["activity"] == "Lunch")["start_time"] == "13:00"

    d = chat(client, "seri", sid)  # Tamil "ok" -> confirm (no AI intent call needed)
    assert d["intent"] == "CONFIRMATION"
    lunch = next(i for i in client.get("/api/v1/schedules/today").get_json()["data"]["items"]
                 if i["activity"] == "Lunch")
    assert (lunch["start_time"], lunch["end_time"], lunch["version"]) == ("13:30", "14:30", 2)
    assert lunch["original"]["start_time"] == "13:00"
    change = client.get(f"/api/v1/schedules/changes?item_id={lunch['id']}").get_json()["data"][0]
    assert change["source"] == "chat" and change["reason"] == "Requested via chat"

    # revised schedule used in later answers
    freeze(f"{DAY} 13:15")
    fake_ai.json_responses.append({"intent": "SCHEDULE_QUERY_TIME", "entities": {"time": "13:15"}})
    d = chat(client, "What should I do at 1:15 PM?", sid)
    assert d["data"]["items"] == []  # lunch now starts 13:30
    assert "Nothing is scheduled at 1:15 PM" in facts_sent(fake_ai)


def test_declined_change_not_applied(client, fake_ai, schedule, freeze):
    freeze(f"{DAY} 10:00")
    fake_ai.json_responses.append({"intent": "SCHEDULE_UPDATE", "entities": {"activity": "Testing",
                                                                             "new_start_time": "16:00"}})
    sid = chat(client, "Move testing to 4 PM")["session_id"]
    d = chat(client, "no", sid)
    assert d["data"]["cancelled"]["status"] == "cancelled"
    t = next(i for i in client.get("/api/v1/schedules/today").get_json()["data"]["items"] if i["activity"] == "Testing")
    assert t["start_time"] == "11:00" and t["version"] == 1


def test_ambiguous_change_asks_which(client, fake_ai, schedule, freeze):
    freeze(f"{DAY} 08:30")
    fake_ai.json_responses.append({"intent": "SCHEDULE_UPDATE", "entities": {"activity": "development integration",
                                                                             "new_start_time": "16:00"}})
    d = chat(client, "Move the development integration thing to 4 PM")
    assert d["data"]["status"] == "ambiguous" and len(d["data"]["candidates"]) == 2
    assert client.get("/api/v1/assistant/actions/pending").get_json()["data"] is None


def test_invalid_change_rejected(client, fake_ai, schedule, freeze):
    freeze(f"{DAY} 08:30")
    fake_ai.json_responses.append({"intent": "SCHEDULE_UPDATE", "entities": {"activity": "lunch",
                                                                             "new_start_time": "23:45"}})
    d = chat(client, "Move lunch to 11:45 PM")
    assert d["data"]["status"] == "invalid"


def test_yes_without_pending_action_is_normal_chat(client, fake_ai):
    fake_ai.json_responses.append({"intent": "GENERAL_CHAT", "entities": {}})
    assert chat(client, "yes")["intent"] == "GENERAL_CHAT"


def test_cancel_entry_via_chat(client, fake_ai, schedule, freeze):
    freeze(f"{DAY} 08:30")
    fake_ai.json_responses.append({"intent": "SCHEDULE_UPDATE", "entities": {"activity": "Python Learning"}})
    sid = chat(client, "Cancel python learning today")["session_id"]
    chat(client, "yes", sid)
    assert len(client.get("/api/v1/schedules/today").get_json()["data"]["items"]) == 4


# ---------- REST endpoints

def test_assistant_rest_endpoints(client, fake_ai, schedule, freeze):
    freeze(f"{DAY} 13:20")
    cur = client.get("/api/v1/assistant/current").get_json()["data"]
    assert cur["current"][0]["activity"] == "Lunch" and cur["next"]["activity"] == "Python Learning"
    assert client.get("/api/v1/assistant/next?limit=2").get_json()["data"]["next"][0]["activity"] == "Python Learning"
    today = client.get("/api/v1/assistant/today").get_json()["data"]
    assert len(today["completed_or_past"]) == 3 and len(today["pending"]) == 2
    assert client.get("/api/v1/assistant/tomorrow").get_json()["data"]["has_schedule"] is False

    r = client.post("/api/v1/assistant/schedule-update", json={"activity": "Python Learning",
                                                               "new_start_time": "15:00", "reason": "Meeting"})
    assert r.status_code == 201
    aid = r.get_json()["data"]["action"]["id"]
    r = client.post(f"/api/v1/assistant/actions/{aid}/confirm")
    assert r.get_json()["data"]["item"]["start_time"] == "15:00"
    assert client.post(f"/api/v1/assistant/actions/{aid}/confirm").status_code == 409


def test_stale_pending_action_rejected(client, fake_ai, schedule, freeze):
    freeze(f"{DAY} 08:30")
    r = client.post("/api/v1/assistant/schedule-update", json={"activity": "Lunch", "new_start_time": "13:30"})
    aid = r.get_json()["data"]["action"]["id"]
    lunch = r.get_json()["data"]["action"]["payload"]["item_id"]
    client.patch(f"/api/v1/schedules/items/{lunch}", json={"activity": "Team lunch"})  # edited meanwhile
    assert client.post(f"/api/v1/assistant/actions/{aid}/confirm").status_code == 409

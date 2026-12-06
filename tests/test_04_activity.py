"""Module 3 – AI Hourly Activity Tracker."""
from datetime import date, time

import pytest

from app.services import activity_service
from app.utils.errors import AIServiceError
from tests.test_03_schedule import upload_and_approve

DAY = "2026-12-03"


def ai_cls(category, desc="Did something", conf=0.9, matches=None):
    return {"category": category, "description": desc, "confidence": conf, "matches_plan": matches}


# ---------- goals

def test_daily_goals_crud(client, freeze):
    freeze(f"{DAY} 09:05")
    r = client.post("/api/v1/activities/goals", json={"goals": ["Finish API integration",
                                                                {"goal": "Learn Python", "priority": 5}]})
    assert r.status_code == 201
    goals = r.get_json()["data"]["goals"]
    assert goals[0]["goal"] == "Learn Python"  # higher priority first
    # duplicates ignored
    r = client.post("/api/v1/activities/goals", json={"goals": ["Learn Python"]})
    assert r.get_json()["data"]["created"] == []
    gid = goals[1]["id"]
    assert client.patch(f"/api/v1/activities/goals/{gid}", json={"status": "achieved"}).get_json()["data"]["status"] == "achieved"
    assert client.patch(f"/api/v1/activities/goals/{gid}", json={"status": "bogus"}).status_code == 422
    assert client.delete(f"/api/v1/activities/goals/{gid}").status_code == 200
    slots = client.get("/api/v1/activities/slots").get_json()["data"]
    assert next(s for s in slots if s["slot_type"] == "daily_goal")["status"] == "completed"


@pytest.mark.parametrize("body", [{}, {"goals": []}, {"goals": [""]}, {"goals": ["x" * 501]},
                                  {"goals": [{"goal": "a", "priority": 9}]}])
def test_goal_validation(client, body):
    assert client.post("/api/v1/activities/goals", json=body).status_code == 422


# ---------- check-ins

def test_slots_created_for_day(client, freeze):
    freeze(f"{DAY} 08:00")
    slots = client.get("/api/v1/activities/slots").get_json()["data"]
    hourly = [s for s in slots if s["slot_type"] == "hourly"]
    assert len(hourly) == 12 and hourly[0]["start_time"] == "09:00" and hourly[-1]["end_time"] == "21:00"
    assert len(client.get("/api/v1/activities/slots").get_json()["data"]) == 14  # idempotent


def test_checkin_defaults_to_previous_hour_and_matches_plan(client, fake_ai, freeze):
    freeze(f"{DAY} 08:00")
    upload_and_approve(client)
    freeze(f"{DAY} 10:05")
    fake_ai.json_responses.append(ai_cls("productive_work", "Worked on Angular components", matches=True))
    r = client.post("/api/v1/activities/checkins", json={"response": "Built the Angular dashboard components"})
    d = r.get_json()["data"]
    assert r.status_code == 201
    assert (d["date"], d["start_time"], d["end_time"]) == (DAY, "09:00", "10:00")
    assert d["category"] == "productive_work" and d["classification_source"] == "ai"
    assert d["matches_plan"] is True and d["schedule_item_id"] is not None
    # planned activity was given to the AI
    assert "Angular Development" in fake_ai.calls[-1][1]
    slot = next(s for s in client.get("/api/v1/activities/slots").get_json()["data"]
                if s["slot_type"] == "hourly" and s["start_time"] == "09:00")
    assert slot["status"] == "completed"


def test_duplicate_checkin_rejected(client, fake_ai, freeze):
    freeze(f"{DAY} 10:05")
    fake_ai.json_responses += [ai_cls("learning"), ai_cls("learning")]
    assert client.post("/api/v1/activities/checkins", json={"response": "Studied SQL"}).status_code == 201
    r = client.post("/api/v1/activities/checkins", json={"response": "Studied SQL again"})
    assert r.status_code == 409 and "activity_id" in r.get_json()["error"]["details"]


def test_break_never_classified_as_distraction(client, fake_ai, freeze):
    freeze(f"{DAY} 14:05")
    fake_ai.json_responses.append(ai_cls("distraction", "Had lunch"))
    d = client.post("/api/v1/activities/checkins", json={"response": "Had lunch and a short tea break"}).get_json()["data"]
    assert d["category"] == "break"


def test_keyword_fallback_when_ai_down(client, fake_ai, freeze):
    freeze(f"{DAY} 12:05")
    fake_ai.json_responses.append(AIServiceError("down"))
    d = client.post("/api/v1/activities/checkins", json={"response": "Scrolling Instagram reels"}).get_json()["data"]
    assert d["category"] == "distraction" and d["classification_source"] == "fallback"


@pytest.mark.parametrize("text,cat", [
    ("Lunch with team", "break"),
    ("Completed a Udemy course module on Flask", "learning"),
    ("Fixed the login bug", "productive_work"),
    ("Went to the bank", "personal_activity"),
    ("hmm", "unclassified"),
])
def test_keyword_classifier(text, cat):
    assert activity_service.keyword_classify(text)[0] == cat


def test_invalid_ai_category_falls_back(client, fake_ai, freeze):
    freeze(f"{DAY} 11:05")
    fake_ai.json_responses.append({"category": "wasted_time", "description": "x"})
    d = client.post("/api/v1/activities/checkins", json={"response": "Debugging the API"}).get_json()["data"]
    assert d["category"] == "productive_work" and d["classification_source"] == "fallback"


@pytest.mark.parametrize("now,body,code", [
    (f"{DAY} 09:30", {"response": "x"}, 422),                               # no finished hour yet
    (f"{DAY} 10:05", {"response": "x", "start_time": "15:00"}, 422),        # future
    (f"{DAY} 10:05", {"response": "x", "start_time": "08:00"}, 422),        # outside window
    (f"{DAY} 10:05", {"response": "x", "start_time": "09:30"}, 422),        # not on the hour
    (f"{DAY} 10:05", {"response": ""}, 422),
    (f"{DAY} 10:05", {"response": "x", "date": "2026-11-01", "start_time": "09:00"}, 422),  # >7 days old
])
def test_checkin_validation(client, fake_ai, freeze, now, body, code):
    freeze(now)
    assert client.post("/api/v1/activities/checkins", json=body).status_code == code


def test_explicit_earlier_slot_and_after_hours_default(client, fake_ai, freeze):
    freeze(f"{DAY} 22:30")
    fake_ai.json_responses += [ai_cls("learning"), ai_cls("productive_work")]
    d = client.post("/api/v1/activities/checkins", json={"response": "Read docs"}).get_json()["data"]
    assert d["start_time"] == "20:00"  # last slot of the day
    d = client.post("/api/v1/activities/checkins", json={"response": "Coding", "start_time": "14:00"}).get_json()["data"]
    assert d["start_time"] == "14:00"


# ---------- missed check-ins + corrections

def test_missed_checkins_and_late_replacement(client, fake_ai, freeze, app):
    freeze(f"{DAY} 13:10")
    with app.app_context():
        created = activity_service.mark_missed(_uid(client), date(2026, 12, 3), time(13))
        assert len(created) == 4  # 9-10, 10-11, 11-12, 12-13
        assert activity_service.mark_missed(_uid(client), date(2026, 12, 3), time(13)) == []  # idempotent
    missed = client.get("/api/v1/activities/missed").get_json()
    assert missed["meta"]["total"] == 4
    assert all(m["category"] == "missed_checkin" for m in missed["data"])
    # late check-in for a missed hour replaces it, with history
    fake_ai.json_responses.append(ai_cls("productive_work"))
    r = client.post("/api/v1/activities/checkins", json={"response": "Was in a client meeting", "start_time": "10:00"})
    assert r.status_code == 201
    d = r.get_json()["data"]
    assert d["category"] == "productive_work" and d["revision_history"][0]["category"] == "missed_checkin"
    assert client.get("/api/v1/activities/missed").get_json()["meta"]["total"] == 3


def _uid(client):
    client.get("/api/v1/activities/slots")  # ensures default user 1 exists
    return 1


def test_correction_keeps_history(client, fake_ai, freeze):
    freeze(f"{DAY} 15:05")
    fake_ai.json_responses.append(ai_cls("distraction", "Browsed YouTube"))
    aid = client.post("/api/v1/activities/checkins", json={"response": "YouTube"}).get_json()["data"]["id"]
    r = client.put(f"/api/v1/activities/{aid}", json={"category": "learning", "reason": "It was a tutorial video"})
    d = r.get_json()["data"]
    assert d["category"] == "learning" and d["is_corrected"] and d["classification_source"] == "user"
    assert d["revision_history"][0]["category"] == "distraction"
    assert d["revision_history"][0]["reason"] == "It was a tutorial video"
    # response correction triggers re-classification
    fake_ai.json_responses.append(ai_cls("learning", "Watched a Flask tutorial"))
    d = client.put(f"/api/v1/activities/{aid}", json={"user_response": "Watched Flask tutorial on YouTube"}).get_json()["data"]
    assert d["ai_description"] == "Watched a Flask tutorial" and len(d["revision_history"]) == 2
    assert client.put(f"/api/v1/activities/{aid}", json={"category": "missed_checkin"}).status_code == 422
    assert client.put(f"/api/v1/activities/{aid}", json={}).status_code == 422


def test_daily_view_history_pending(client, fake_ai, freeze):
    freeze(f"{DAY} 12:05")
    fake_ai.json_responses.append(ai_cls("learning"))
    client.post("/api/v1/activities/checkins", json={"response": "Studied", "start_time": "09:00"})
    view = client.get("/api/v1/activities").get_json()["data"]
    assert len(view["activities"]) == 1 and len(view["slots"]) == 14
    pending = client.get("/api/v1/activities/checkins/pending").get_json()["data"]
    assert [p["start_time"] for p in pending] == ["10:00", "11:00"]
    hist = client.get("/api/v1/activities/history?category=learning").get_json()
    assert hist["meta"]["total"] == 1
    assert client.get("/api/v1/activities/history?category=bogus").status_code == 422

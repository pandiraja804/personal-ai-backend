"""Module 5 – AI Productivity Analyzer: deterministic calculations + AI separation."""
from datetime import date, time

import pytest

from app.extensions import db
from app.models import ActivityLog, ScheduleItem
from app.services import productivity_service as ps
from app.utils.errors import AIServiceError
from tests.test_03_schedule import upload_and_approve

YDAY = date(2026, 12, 2)
ROWS = [["Date", "Start Time", "End Time", "Activity"],
        [str(YDAY), "09:00", "10:00", "Angular Development"],
        [str(YDAY), "10:00", "11:00", "API Integration"],
        [str(YDAY), "11:00", "12:00", "Testing"],
        [str(YDAY), "13:00", "14:00", "Lunch"],
        [str(YDAY), "14:00", "15:00", "Python Learning"]]


def add_log(user_id, d, start, end, cat, text=None, item=None, matches=None):
    db.session.add(ActivityLog(user_id=user_id, activity_date=d, start_time=start, end_time=end, category=cat,
                               user_response=text, classification_source="ai", schedule_item_id=item,
                               matches_plan=matches))


@pytest.fixture
def spec_day(client, app, freeze):
    """Spec example: 5h productive, 1h distraction, Python learning not completed."""
    freeze("2026-12-03 08:00")
    upload_and_approve(client, ROWS)
    with app.app_context():
        items = {i.activity: i.id for i in db.session.query(ScheduleItem).all()}
        add_log(1, YDAY, time(9), time(10), "productive_work", "Angular components", items["Angular Development"], True)
        add_log(1, YDAY, time(10), time(11), "productive_work", "API integration work", items["API Integration"], True)
        add_log(1, YDAY, time(11), time(12), "productive_work", "Testing the API", items["Testing"], True)
        add_log(1, YDAY, time(12), time(13), "productive_work", "Client meeting")
        add_log(1, YDAY, time(13), time(14), "break", "Had lunch", items["Lunch"], True)
        add_log(1, YDAY, time(14), time(15), "distraction", "Watched YouTube", items["Python Learning"], False)
        add_log(1, YDAY, time(15), time(16), "productive_work", "Coding")
        add_log(1, YDAY, time(16), time(17), "missed_checkin")
        db.session.commit()
    return items


def test_daily_measured_metrics(client, fake_ai, spec_day):
    fake_ai.json_responses.append({"feedback": "Solid day.", "recommendations": ["Tomorrow, prioritize Python learning."]})
    r = client.post("/api/v1/productivity/reports/daily", json={"date": str(YDAY)})
    assert r.status_code == 201
    d = r.get_json()["data"]
    m = d["measured"]
    assert m["minutes"]["productive_work"] == 300          # 5 hours
    assert m["minutes"]["distraction"] == 60               # 1 hour
    assert m["minutes"]["break"] == 60                     # break is not distraction
    assert m["minutes"]["tracked_total"] == 420
    assert m["missed_checkins"] == 1 and m["missed_minutes_not_counted"] == 60  # not wasted
    assert m["planned_tasks"] == {"total": 5, "completed": 4, "incomplete": 1, "no_data": 0}
    assert m["schedule_adherence_percent"] == 80.0
    python = next(p for p in m["plan_vs_actual"] if p["planned"]["activity"] == "Python Learning")
    assert python["status"] == "incomplete"
    # AI output is separate from measured data
    assert d["ai_generated"]["feedback"] == "Solid day."
    assert d["ai_generated"]["recommendations"][0] == {"text": "Tomorrow, prioritize Python learning.", "source": "ai"}
    # the AI received only measured data and the rules
    prompt = fake_ai.calls[-1][1]
    assert "not wasted" in prompt and "do not invent" in prompt.lower()
    # stored & retrievable
    assert client.get(f"/api/v1/productivity/reports/daily?date={YDAY}").get_json()["data"]["measured"]["minutes"]["productive_work"] == 300
    assert len(client.get("/api/v1/productivity/reports/daily/history").get_json()["data"]) == 1


def test_rule_recommendations_when_ai_down(client, fake_ai, spec_day):
    fake_ai.json_responses.append(AIServiceError("down"))
    d = client.post("/api/v1/productivity/reports/daily", json={"date": str(YDAY)}).get_json()["data"]
    recs = d["ai_generated"]["recommendations"]
    assert recs and recs[0]["source"] == "rules" and "Python Learning" in recs[0]["text"]


def test_overlapping_intervals_not_double_counted(app, ctx, user):
    add_log(user.id, YDAY, time(9), time(10), "productive_work")
    db.session.add(ActivityLog(user_id=user.id, activity_date=YDAY, start_time=time(9, 30), end_time=time(10, 30),
                               category="learning", classification_source="user"))
    add_log(user.id, YDAY, time(10), time(11), "productive_work")
    db.session.commit()
    m = ps.compute_daily(user.id, YDAY)
    assert m["tracked_minutes"] == 120
    assert m["minutes"]["productive_work"] == 90 and m["minutes"]["learning"] == 30


def test_no_data_is_not_failure(client, fake_ai, freeze):
    freeze("2026-12-03 08:00")
    upload_and_approve(client, ROWS)
    m = client.get(f"/api/v1/productivity/reports/daily/live?date={YDAY}").get_json()["data"]
    assert m["planned"]["no_data"] == 5 and m["planned"]["incomplete"] == 0
    assert m["adherence_percent"] is None and m["focus_ratio_percent"] is None
    assert m["minutes"]["distraction"] == 0


def test_upcoming_items_not_counted_incomplete(client, freeze):
    freeze("2026-12-02 12:30")
    upload_and_approve(client, ROWS)
    m = client.get(f"/api/v1/productivity/reports/daily/live?date={YDAY}").get_json()["data"]
    assert m["planned"]["upcoming"] == 2


def test_future_report_rejected(client, freeze):
    freeze("2026-12-03 08:00")
    assert client.post("/api/v1/productivity/reports/daily", json={"date": "2026-12-10"}).status_code == 422


def test_missing_report_404(client):
    assert client.get("/api/v1/productivity/reports/daily?date=2026-11-01").status_code == 404


def test_weekly_monthly_trends_wastage(client, fake_ai, spec_day):
    w = client.get(f"/api/v1/productivity/weekly?date={YDAY}").get_json()["data"]
    m = w["measured"]
    assert m["period_type"] == "weekly" and m["start_date"] == "2026-11-30"
    assert m["minutes"]["productive_work"] == 300 and m["days_with_tracked_data"] == 1
    assert m["focus_ratio_percent"] == round(300 * 100 / 420, 1)
    assert m["most_often_incomplete"] == [{"activity": "Python Learning", "times": 1}]
    assert w["ai_generated"]["summary"] is None  # AI only on request
    mo = client.get(f"/api/v1/productivity/monthly?date={YDAY}").get_json()["data"]["measured"]
    assert mo["start_date"] == "2026-12-01" and mo["end_date"] == "2026-12-31"
    t = client.get("/api/v1/productivity/trends?days=7").get_json()["data"]
    assert t["days_with_data"] == 1 and t["trend"]["focus_ratio_percent"]["direction"] == "insufficient_data"
    wst = client.get(f"/api/v1/productivity/time-wastage?start_date={YDAY}&end_date={YDAY}").get_json()["data"]
    assert wst["distraction_minutes"] == 60 and wst["by_hour"] == {"14:00": 1}
    pva = client.get(f"/api/v1/productivity/plan-vs-actual?start_date={YDAY}").get_json()["data"]
    assert len(pva) == 5


def test_weekly_with_ai_summary(client, fake_ai, spec_day):
    fake_ai.json_responses.append({"feedback": "Good week.", "recommendations": ["Keep going"]})
    w = client.get(f"/api/v1/productivity/weekly?date={YDAY}&include_ai=true").get_json()["data"]
    assert w["ai_generated"]["summary"] == "Good week."


def test_productivity_via_chat(client, fake_ai, spec_day):
    fake_ai.json_responses.append({"intent": "PRODUCTIVITY_REPORT", "entities": {"period": "daily", "date": str(YDAY)}})
    r = client.post("/api/v1/chat/messages", json={"message": "How productive was I yesterday?"})
    facts = [c for c in fake_ai.calls if c[0] == "text"][-1][1]
    assert "productive 5h 0m" in facts and "distraction 1h 0m" in facts
    assert "not completed: Python Learning" in facts and "not wasted" in facts


def test_chat_report_without_data(client, fake_ai, freeze):
    freeze("2026-12-03 10:00")
    fake_ai.json_responses.append({"intent": "PRODUCTIVITY_REPORT", "entities": {"period": "weekly"}})
    client.post("/api/v1/chat/messages", json={"message": "weekly report"})
    facts = [c for c in fake_ai.calls if c[0] == "text"][-1][1]
    assert "no tracked activity data" in facts and "Do NOT invent" in facts


def test_period_validation(client):
    assert client.get("/api/v1/productivity/plan-vs-actual?start_date=2026-12-10&end_date=2026-12-01").status_code == 422
    assert client.get("/api/v1/productivity/trends?days=500").status_code == 422

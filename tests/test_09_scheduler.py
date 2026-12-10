"""Step 12 – scheduler behaviour: idempotent reconcile, recovery after restart, notifications API."""
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from app.extensions import db
from app.models import Notification
from app.services import scheduler_service
from app.utils import datetime_utils
from tests.test_03_schedule import upload_and_approve

IST = ZoneInfo("Asia/Kolkata")
DAY = "2026-12-03"


def at(app, hhmm, day=DAY):
    dt = datetime.strptime(f"{day} {hhmm}", "%Y-%m-%d %H:%M").replace(tzinfo=IST)
    datetime_utils.freeze_now(dt)
    with app.app_context():
        return scheduler_service.reconcile(dt)


def notes(client, **params):
    q = "&".join(f"{k}={v}" for k, v in params.items())
    return client.get(f"/api/v1/notifications?{q}").get_json()


@pytest.fixture
def setup_user(client, freeze):
    freeze(f"{DAY} 08:00")
    upload_and_approve(client)  # creates default user 1 + schedule


def test_goal_and_hourly_prompts_idempotent(client, app, fake_ai, setup_user):
    assert at(app, "08:59")["goal_prompts"] == 0
    assert at(app, "09:00")["goal_prompts"] == 1
    assert at(app, "09:00")["goal_prompts"] == 0          # duplicate trigger -> nothing
    assert at(app, "10:00")["checkin_prompts"] == 1
    assert at(app, "10:00")["checkin_prompts"] == 0
    data = notes(client)["data"]
    assert [n["type"] for n in data] == ["hourly_checkin_prompt", "daily_goal_prompt"]
    assert "Planned: Angular Development" in data[0]["message"]
    assert data[0]["payload"]["start_time"] == "09:00"


def test_goal_prompt_skipped_if_goals_already_set(client, app, setup_user):
    client.post("/api/v1/activities/goals", json={"goals": ["Ship it"]})
    assert at(app, "09:05")["goal_prompts"] == 0


def test_answered_slot_not_prompted(client, app, fake_ai, setup_user, freeze):
    freeze(f"{DAY} 10:00")
    fake_ai.json_responses.append({"category": "productive_work", "confidence": 0.9})
    client.post("/api/v1/activities/checkins", json={"response": "Angular work", "start_time": "09:00"})
    assert at(app, "10:01")["checkin_prompts"] == 0


def test_recovery_after_downtime_groups_old_prompts(client, app, setup_user):
    at(app, "09:00")
    # backend down 09:01 - 14:20; restart recovery
    r = at(app, "14:20")
    assert r["recovered_prompts"] == 4    # 9-10 .. 12-13 ended > 60 min ago -> one grouped notification
    assert r["checkin_prompts"] == 1      # 13-14 ended 20 min ago -> normal prompt
    types = [n["type"] for n in notes(client)["data"]]
    assert types.count("missed_checkin_recovery") == 1
    assert at(app, "14:25") == {k: 0 for k in r}  # nothing duplicated


def test_full_day_closure_and_finalize(client, app, fake_ai, setup_user, freeze):
    for h in ["09:00", "10:00", "11:00", "12:00"]:
        at(app, h)
    freeze(f"{DAY} 12:05")
    fake_ai.json_responses.append({"category": "productive_work", "confidence": 0.9, "matches_plan": True})
    client.post("/api/v1/activities/checkins", json={"response": "API integration", "start_time": "10:00"})
    for h in ["13:00", "14:00", "15:00", "16:00", "17:00", "18:00", "19:00", "20:00", "21:00"]:
        at(app, h)
    r = at(app, "21:01")
    assert notes(client, status="unread")["meta"]["unread"] >= 12
    assert any(n["type"] == "daily_closure" for n in notes(client)["data"])
    fake_ai.json_responses.append({"feedback": "Fair day.", "recommendations": ["Start Python earlier."]})
    r = at(app, "23:30")
    assert r["missed_marked"] == 11 and r["reports"] == 1
    report = client.get(f"/api/v1/productivity/reports/daily?date={DAY}").get_json()["data"]
    assert report["measured"]["minutes"]["productive_work"] == 60
    assert report["measured"]["missed_checkins"] == 11
    assert report["measured"]["minutes"]["distraction"] == 0  # missed != wasted
    assert at(app, "23:45")["reports"] == 0
    # next morning: goal prompt carries yesterday's recommendation
    at(app, "09:00", "2026-12-04")
    goal = next(n for n in notes(client)["data"] if n["type"] == "daily_goal_prompt"
                and n["payload"]["date"] == "2026-12-04")
    assert "Start Python earlier." in goal["message"]


def test_finalize_recovered_next_day_after_overnight_downtime(client, app, fake_ai, setup_user):
    at(app, "10:00")                    # prompted 9-10
    fake_ai.json_responses.append({"feedback": "x", "recommendations": []})
    r = at(app, "07:00", "2026-12-04")  # backend was down 10:01 -> next morning
    assert r["reports"] == 1
    assert r["missed_marked"] == 1      # only the prompted slot; never-prompted hours stay unknown


def test_no_finalize_for_days_without_tracking(client, app, setup_user):
    r = at(app, "08:00", "2026-12-04")  # yesterday (DAY) had no prompts/check-ins at all
    assert r["reports"] == 0 and r["missed_marked"] == 0


def test_notification_api(client, app, setup_user):
    at(app, "10:00")
    body = notes(client, status="unread")
    assert body["meta"]["unread"] == 2
    nid = body["data"][0]["id"]
    assert client.post(f"/api/v1/notifications/{nid}/read").get_json()["data"]["status"] == "read"
    assert notes(client, since_id=nid)["data"] == []
    assert client.patch(f"/api/v1/notifications/{nid}", json={"status": "dismissed"}).status_code == 200
    assert client.patch(f"/api/v1/notifications/{nid}", json={"status": "bogus"}).status_code == 422
    assert client.post("/api/v1/notifications/read-all").get_json()["data"]["updated"] == 1
    assert client.get("/api/v1/notifications?status=bogus").status_code == 422


def test_dedupe_key_unique_in_db(app, client, setup_user):
    from app.services import notification_service
    with app.app_context():
        assert notification_service.create(1, "daily_report", "t", "m", "k1") is not None
        assert notification_service.create(1, "daily_report", "t", "m", "k1") is None
        assert db.session.query(Notification).filter_by(dedupe_key="k1").count() == 1


def test_scheduler_endpoints(client, app, setup_user):
    s = client.get("/api/v1/scheduler/status").get_json()["data"]
    assert s["timezone"] == "Asia/Kolkata" and s["tracking_window"] == "09:00-21:00"
    datetime_utils.freeze_now(datetime(2026, 12, 3, 9, 1, tzinfo=IST))
    assert client.post("/api/v1/scheduler/run").get_json()["data"]["goal_prompts"] == 1


def test_apscheduler_jobs_configured_in_ist(app, monkeypatch):
    """Start the real BackgroundScheduler and check cron triggers (no lock at startup any more)."""
    monkeypatch.setattr(scheduler_service, "_should_skip", lambda: None)
    monkeypatch.setattr(scheduler_service, "_scheduler", None)
    sched = scheduler_service.start_scheduler(app)
    try:
        jobs = {j.id: j for j in sched.get_jobs()}
        assert set(jobs) == {"daily_goal", "hourly_checkin", "daily_closure", "finalize_day", "recovery",
                             "startup_recovery", "user_timezones"}
        assert str(jobs["hourly_checkin"].trigger.timezone) == "Asia/Kolkata"
        assert "hour='10-21'" in str(jobs["hourly_checkin"].trigger)
        assert "hour='9'" in str(jobs["daily_goal"].trigger)
        assert "minute='0,30'" in str(jobs["user_timezones"].trigger)  # users in other timezones
        # calling start again does not duplicate jobs
        assert scheduler_service.start_scheduler(app) is sched and len(sched.get_jobs()) == 7
    finally:
        sched.shutdown(wait=False)
        monkeypatch.setattr(scheduler_service, "_scheduler", None)


def test_run_lock_single_holder_and_released(app):
    """Per-run advisory lock (PostgreSQL pg_try_advisory_lock / MySQL GET_LOCK): one holder at a time,
    released after the run so the next trigger (in any process) can take it."""
    with app.app_context():
        with scheduler_service.run_lock() as first:
            assert first is True
            with scheduler_service.run_lock() as second:  # a second connection = another process
                assert second is False
        with scheduler_service.run_lock() as again:
            assert again is True


def test_job_skips_when_another_process_holds_the_lock(app, monkeypatch):
    calls = []
    monkeypatch.setattr(scheduler_service, "reconcile", lambda *a, **k: calls.append(1) or {})
    with app.app_context():
        with scheduler_service.run_lock() as held:
            assert held
            scheduler_service._job(app, "hourly_checkin")
        assert calls == []
        scheduler_service._job(app, "hourly_checkin")
        assert calls == [1]


def test_manual_run_only_processes_the_caller(client, app, setup_user, monkeypatch):
    from app.models import User

    with app.app_context():
        db.session.add(User(name="Other user"))
        db.session.commit()
    seen = []
    monkeypatch.setattr(scheduler_service, "process_day", lambda uid, d, now: seen.append(uid) or {})
    assert client.post("/api/v1/scheduler/run").status_code == 200
    assert set(seen) == {1}  # yesterday + today for the caller only
    seen.clear()
    with app.app_context():
        scheduler_service.reconcile()  # the scheduled pass still covers every active user
    assert set(seen) == {1, 2}

"""Per-user timezone (users.timezone): "today", schedules and scheduler prompts follow the signed-in user's
zone; the default (Asia/Kolkata) behaves exactly as before."""
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from app.extensions import db
from app.models import CheckinSlot, User
from app.services import scheduler_service
from app.utils import datetime_utils
from tests.test_03_schedule import upload_and_approve

IST, NY = ZoneInfo("Asia/Kolkata"), ZoneInfo("America/New_York")


def today_for(client, user="1"):
    r = client.get("/api/v1/schedules/at?time=10:00", headers={"X-User-Id": user})
    assert r.status_code == 200, r.get_json()
    return r.get_json()["data"]["date"]


def set_tz(client, tz, user="1"):
    return client.patch("/api/v1/memory/profile", json={"timezone": tz}, headers={"X-User-Id": user})


def test_default_timezone_unchanged(client, freeze):
    freeze("2026-12-03 02:00")                                   # 02:00 IST = 15:30 (Dec 2) in New York
    assert today_for(client) == "2026-12-03"
    assert client.get("/api/v1/memory/profile").get_json()["data"]["user"]["timezone"] == "Asia/Kolkata"
    assert client.get("/api/v1/health").get_json()["data"]["timezone"] == "Asia/Kolkata"


def test_user_timezone_changes_today(client, freeze):
    freeze("2026-12-03 02:00")
    r = set_tz(client, "America/New_York")
    assert r.status_code == 200 and r.get_json()["data"]["user"]["timezone"] == "America/New_York"
    assert today_for(client) == "2026-12-02"                     # still the previous evening in New York


@pytest.mark.parametrize("bad", ["Mars/Olympus", "", "UTC+5:30", 530, None])
def test_invalid_timezone_rejected(client, bad):
    assert set_tz(client, bad).status_code == 422
    assert client.get("/api/v1/memory/profile").get_json()["data"]["user"]["timezone"] == "Asia/Kolkata"


def test_each_user_gets_their_own_timezone(client, freeze, ctx):
    db.session.add_all([User(name="Default User"), User(name="London", email="l@example.com", timezone="Europe/London")])
    db.session.commit()
    freeze("2026-12-03 02:00")                                   # 20:30 (Dec 2) in London
    assert today_for(client, "1") == "2026-12-03"
    assert today_for(client, "2") == "2026-12-02"
    assert today_for(client, "1") == "2026-12-03"                # no timezone leaks between requests


def test_timezone_does_not_leak_outside_the_request(client, app, freeze):
    freeze("2026-12-03 02:00")
    set_tz(client, "America/New_York")
    today_for(client)
    with app.app_context():
        assert datetime_utils.get_tz() == IST                    # background code: server default
        with datetime_utils.user_timezone("Europe/London"):
            assert str(datetime_utils.get_tz()) == "Europe/London"
        assert datetime_utils.get_tz() == IST


def test_scheduler_prompts_follow_user_timezone(client, app, fake_ai, freeze):
    freeze("2026-12-03 08:00")
    upload_and_approve(client)                                   # default user 1 + schedule
    set_tz(client, "America/New_York")

    def at(local: str):
        dt = datetime.strptime(local, "%Y-%m-%d %H:%M").replace(tzinfo=NY)
        datetime_utils.freeze_now(dt)
        with app.app_context():
            return scheduler_service.reconcile(dt)

    assert at("2026-12-03 08:59")["goal_prompts"] == 0           # = 19:29 IST: past 09:00 in India, not in NY
    assert at("2026-12-03 09:00")["goal_prompts"] == 1           # 09:00 in New York
    assert at("2026-12-03 09:00")["goal_prompts"] == 0           # idempotent
    with app.app_context():
        slot = db.session.query(CheckinSlot).filter_by(user_id=1, slot_type="daily_goal", status="prompted").one()
        assert slot.slot_date.isoformat() == "2026-12-03"


def test_default_user_scheduler_timeline_unchanged(client, app, fake_ai, freeze):
    freeze("2026-12-03 08:00")
    upload_and_approve(client)
    dt = datetime(2026, 12, 3, 9, 0, tzinfo=IST)
    datetime_utils.freeze_now(dt)
    with app.app_context():
        assert scheduler_service.reconcile(dt)["goal_prompts"] == 1

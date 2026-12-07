"""Step 2-4: app startup, database connection (PostgreSQL or MySQL), model constraints and cascades."""
from datetime import date, time

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, OperationalError

from app.extensions import db
from app.models import (ActivityLog, ChatMessage, ChatSession, PersonalMemory, ScheduleChange, ScheduleItem,
                        SchedulePlan, User, UserProfile)


def test_app_starts_with_testing_config(app):
    assert app.config["TESTING"] is True
    assert app.config["TIMEZONE"] == "Asia/Kolkata"
    assert "_test" in app.config["SQLALCHEMY_DATABASE_URI"]


def test_database_connection(ctx):
    assert db.session.execute(text("SELECT 1")).scalar() == 1
    current = "SELECT current_database()" if db.engine.dialect.name == "postgresql" else "SELECT DATABASE()"
    assert db.session.execute(text(current)).scalar().endswith("_test")


def test_health_endpoint(client):
    r = client.get("/api/v1/health")
    body = r.get_json()
    assert r.status_code == 200
    assert body["success"] is True and body["data"]["database"] == "connected"
    assert "OPENAI_API_KEY" not in r.get_data(as_text=True)


def test_unknown_route_returns_json_404(client):
    r = client.get("/api/v1/does-not-exist")
    assert r.status_code == 404
    assert r.get_json()["success"] is False


def test_user_and_profile_crud_and_cascade(user):
    db.session.add(UserProfile(user_id=user.id, full_name="Raja", skills=["Python", "Angular"]))
    db.session.commit()
    assert db.session.get(User, user.id).profile.skills == ["Python", "Angular"]
    db.session.delete(user)
    db.session.commit()
    assert db.session.execute(text("SELECT COUNT(*) FROM user_profiles")).scalar() == 0


def test_chat_message_role_check_constraint(user):
    s = ChatSession(user_id=user.id)
    db.session.add(s)
    db.session.commit()
    db.session.add(ChatMessage(session_id=s.id, user_id=user.id, role="hacker", content="x"))
    with pytest.raises((IntegrityError, OperationalError)):
        db.session.commit()
    db.session.rollback()


def test_schedule_item_time_order_and_cascade(user):
    plan = SchedulePlan(user_id=user.id, title="Dec", start_date=date(2026, 12, 1), end_date=date(2026, 12, 31))
    db.session.add(plan)
    db.session.flush()
    item = ScheduleItem(plan_id=plan.id, user_id=user.id, original_date=date(2026, 12, 3),
                        original_start_time=time(9), original_end_time=time(10), original_activity="Angular",
                        schedule_date=date(2026, 12, 3), start_time=time(9), end_time=time(10), activity="Angular")
    db.session.add(item)
    db.session.flush()
    db.session.add(ScheduleChange(item_id=item.id, user_id=user.id, change_type="update", version_after=2))
    db.session.commit()

    bad = ScheduleItem(plan_id=plan.id, user_id=user.id, original_date=date(2026, 12, 3),
                       original_start_time=time(11), original_end_time=time(10), original_activity="Bad",
                       schedule_date=date(2026, 12, 3), start_time=time(11), end_time=time(10), activity="Bad")
    db.session.add(bad)
    with pytest.raises((IntegrityError, OperationalError)):
        db.session.commit()
    db.session.rollback()

    db.session.delete(db.session.get(SchedulePlan, plan.id))
    db.session.commit()
    assert db.session.execute(text("SELECT COUNT(*) FROM schedule_items")).scalar() == 0
    assert db.session.execute(text("SELECT COUNT(*) FROM schedule_changes")).scalar() == 0


def test_activity_log_unique_slot(user):
    kw = dict(user_id=user.id, activity_date=date(2026, 12, 3), start_time=time(9), end_time=time(10),
              category="learning", classification_source="ai")
    db.session.add(ActivityLog(**kw))
    db.session.commit()
    db.session.add(ActivityLog(**kw))
    with pytest.raises(IntegrityError):
        db.session.commit()
    db.session.rollback()


def test_activity_category_check(user):
    db.session.add(ActivityLog(user_id=user.id, activity_date=date(2026, 12, 3), start_time=time(9),
                               end_time=time(10), category="wasted_time", classification_source="ai"))
    with pytest.raises((IntegrityError, OperationalError)):
        db.session.commit()
    db.session.rollback()


def test_memory_importance_check(user):
    db.session.add(PersonalMemory(user_id=user.id, category="skill", title="x", content="y", importance=9))
    with pytest.raises((IntegrityError, OperationalError)):
        db.session.commit()
    db.session.rollback()


def test_tamil_text_round_trip(user):
    s = ChatSession(user_id=user.id)
    db.session.add(s)
    db.session.flush()
    db.session.add(ChatMessage(session_id=s.id, user_id=user.id, role="user", content="இப்போ என்ன பண்ணணும்?"))
    db.session.commit()
    assert db.session.query(ChatMessage).one().content == "இப்போ என்ன பண்ணணும்?"

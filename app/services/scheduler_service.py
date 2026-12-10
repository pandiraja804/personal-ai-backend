"""Background scheduling (APScheduler) with database-backed state and restart recovery.

Design:
- The DATABASE is the source of truth (checkin_slots + notifications.dedupe_key), not APScheduler memory.
- Every job calls `reconcile(now)`, which executes whatever is due and not yet done. It is idempotent,
  so restarts, duplicate triggers, or a second process cannot create duplicate reminders.
- On startup (and every 15 min) `reconcile` runs as a recovery pass for anything missed during downtime.
- Every web process runs APScheduler, but each job run first takes a database advisory lock
  (MySQL GET_LOCK / PostgreSQL pg_try_advisory_lock) and skips if another process holds it. So exactly one
  process does the work per trigger, and a process that starts while an old one is shutting down
  (deploys) still runs the next trigger.

Timeline (in each USER's timezone, users.timezone, default Asia/Kolkata; tracking window 09:00-21:00).
The fixed cron jobs follow the default timezone; the `user_timezones` job (every :00/:30) serves users
whose local hours fall at other server times:
  09:00          daily goal prompt (+ yesterday's top recommendation)
  10:00..21:00   hourly check-in prompt for the previous hour
  21:00          daily closure
  23:30          finalize: open slots -> missed check-ins; daily report (+AI feedback) -> notification
"""
import logging
import os
import sys
from contextlib import contextmanager
from datetime import date, datetime, time, timedelta

from flask import Flask, current_app
from sqlalchemy import select, text

from ..extensions import db
from ..models import CheckinSlot, DailySummary, User
from ..utils.datetime_utils import fmt_time_12h, get_tz, now_local, user_timezone, utcnow_naive
from . import activity_service, notification_service, productivity_service, schedule_service

log = logging.getLogger(__name__)

FINALIZE_AT = time(23, 30)
GROUP_RECOVERY_AFTER_MIN = 60
LOCK_NAME = "personal_ai_assistant_scheduler"

_scheduler = None
_status: dict = {"running": False, "last_reconcile": None, "last_result": None, "reason": None}


# ---------------------------------------------------------------- core (idempotent)

def _due(d: date, t: time, now: datetime) -> bool:
    return datetime.combine(d, t, tzinfo=now.tzinfo) <= now


def _minutes_late(d: date, t: time, now: datetime) -> float:
    return (now - datetime.combine(d, t, tzinfo=now.tzinfo)).total_seconds() / 60


def process_day(user_id: int, d: date, now: datetime) -> dict:
    """Run every event for user/day that is due at `now` and not yet done."""
    stats = {"goal_prompts": 0, "checkin_prompts": 0, "recovered_prompts": 0, "closures": 0, "missed_marked": 0,
             "reports": 0}
    start_h, end_h = activity_service.tracking_hours()
    slots = activity_service.ensure_slots(user_id, d)

    # 1) daily goal prompt
    goal_slot = next(s for s in slots if s.slot_type == "daily_goal")
    if goal_slot.status == "pending" and _due(d, goal_slot.start_time, now) and d == now.date():
        if activity_service.get_goals(user_id, d):
            goal_slot.status, goal_slot.completed_at = "completed", utcnow_naive()
        else:
            yrec = _yesterday_recommendation(user_id, d)
            msg = "Good morning! What are your most important goals for today?"
            if yrec:
                msg += f" (From yesterday's review: {yrec})"
            n = notification_service.create(user_id, "daily_goal_prompt", "Set today's goals", msg,
                                            f"goal:{user_id}:{d}", {"date": d.isoformat(), "action": "chat"},
                                            goal_slot.id)
            goal_slot.status, goal_slot.prompted_at = "prompted", utcnow_naive()
            goal_slot.recovered = _minutes_late(d, goal_slot.start_time, now) > 10
            stats["goal_prompts"] += bool(n)
        db.session.commit()

    # 2) hourly prompts (due at slot end)
    overdue_group = []
    for s in (x for x in slots if x.slot_type == "hourly" and x.status == "pending" and _due(d, x.end_time, now)):
        if _has_log(user_id, d, s.start_time):
            s.status = "completed"
            continue
        if d < now.date():
            continue  # past day: finalize handles it
        late = _minutes_late(d, s.end_time, now)
        if late > GROUP_RECOVERY_AFTER_MIN:
            overdue_group.append(s)
            continue
        planned = schedule_service.items_at(user_id, d, s.start_time)
        plan_txt = f" Planned: {planned[0].activity}." if planned else ""
        msg = (f"It's {fmt_time_12h(s.end_time)}. What did you do between {fmt_time_12h(s.start_time)} and "
               f"{fmt_time_12h(s.end_time)}?{plan_txt}")
        n = notification_service.create(user_id, "hourly_checkin_prompt", "Hourly check-in", msg,
                                        f"checkin:{user_id}:{d}:{s.start_time:%H}",
                                        {"date": d.isoformat(), "start_time": s.start_time.strftime("%H:%M"),
                                         "end_time": s.end_time.strftime("%H:%M"),
                                         "planned": planned[0].activity if planned else None}, s.id)
        s.status, s.prompted_at, s.recovered = "prompted", utcnow_naive(), late > 10
        stats["checkin_prompts"] += bool(n)
    if overdue_group:
        ranges = ", ".join(f"{fmt_time_12h(s.start_time)}-{fmt_time_12h(s.end_time)}" for s in overdue_group)
        key = f"recovery:{user_id}:{d}:{overdue_group[0].start_time:%H}-{overdue_group[-1].start_time:%H}"
        notification_service.create(user_id, "missed_checkin_recovery", "Catch up on check-ins",
                                    f"I couldn't ask you earlier. What did you do during: {ranges}?", key,
                                    {"date": d.isoformat(), "slots": [s.start_time.strftime("%H:%M") for s in overdue_group]})
        for s in overdue_group:
            s.status, s.prompted_at, s.recovered = "prompted", utcnow_naive(), True
        stats["recovered_prompts"] += len(overdue_group)
    db.session.commit()

    # 3) closure
    closure = next(s for s in slots if s.slot_type == "closure")
    if closure.status == "pending" and _due(d, closure.start_time, now):
        if d == now.date():
            pending = activity_service.pending_checkins(user_id, d)
            msg = "Your tracking day is over. Great effort today!"
            if pending:
                msg += f" {len(pending)} check-in(s) are still open; reply before 11:30 PM to include them in today's report."
            notification_service.create(user_id, "daily_closure", "Day complete", msg, f"closure:{user_id}:{d}",
                                        {"date": d.isoformat(), "open_checkins": len(pending)}, closure.id)
            stats["closures"] += 1
        closure.status, closure.completed_at = "completed", utcnow_naive()
        db.session.commit()

    # 4) finalize (missed check-ins + report); runs late at night or during next-day recovery
    if _due(d, FINALIZE_AT, now) and not _report_done(user_id, d) and _tracking_active(user_id, d):
        missed = activity_service.mark_missed(user_id, d, time(end_h), only_prompted=True)
        stats["missed_marked"] += len(missed)
        report = productivity_service.generate_daily_report(user_id, d, include_ai=True)
        r = report.to_dict()
        mins = r["measured"]["minutes"]
        recs = [x["text"] for x in r["ai_generated"]["recommendations"]]
        msg = (f"Daily report for {d:%d %b}: productive {mins['productive_work']} min, learning {mins['learning']} min, "
               f"distraction {mins['distraction']} min, {r['measured']['missed_checkins']} missed check-in(s).")
        if recs:
            msg += f" Tomorrow: {recs[0]}"
        notification_service.create(user_id, "daily_report", "Your daily productivity report", msg,
                                    f"report:{user_id}:{d}", {"date": d.isoformat()})
        stats["reports"] += 1
    return stats


def _has_log(user_id: int, d: date, start: time) -> bool:
    from ..models import ActivityLog
    return db.session.scalar(select(ActivityLog.id).where(ActivityLog.user_id == user_id,
                                                          ActivityLog.activity_date == d,
                                                          ActivityLog.start_time == start)) is not None


def _tracking_active(user_id: int, d: date) -> bool:
    """Only finalize days where tracking actually happened (a prompt was sent or a check-in exists)."""
    from ..models import ActivityLog
    prompted = db.session.scalar(select(CheckinSlot.id).where(
        CheckinSlot.user_id == user_id, CheckinSlot.slot_date == d, CheckinSlot.slot_type == "hourly",
        CheckinSlot.status != "pending").limit(1))
    logged = db.session.scalar(select(ActivityLog.id).where(ActivityLog.user_id == user_id,
                                                            ActivityLog.activity_date == d).limit(1))
    return prompted is not None or logged is not None


def _report_done(user_id: int, d: date) -> bool:
    from ..models import Notification
    return db.session.scalar(select(Notification.id).where(Notification.dedupe_key == f"report:{user_id}:{d}")) is not None


def _yesterday_recommendation(user_id: int, d: date) -> str | None:
    row = db.session.scalar(select(DailySummary).where(DailySummary.user_id == user_id,
                                                       DailySummary.summary_date == d - timedelta(days=1)))
    if row and row.ai_recommendations:
        first = row.ai_recommendations[0]
        return first.get("text") if isinstance(first, dict) else str(first)
    return None


def reconcile(now: datetime | None = None, user_ids: list[int] | None = None) -> dict:
    """Idempotent catch-up: yesterday (finalize) + today, for all active users or only `user_ids`."""
    now = now or now_local()
    totals: dict = {}
    q = select(User.id, User.timezone).where(User.is_active.is_(True))
    if user_ids is not None:
        q = q.where(User.id.in_(user_ids))
    users = db.session.execute(q).all()
    for uid, tz_name in users:
        # Each user's day, prompts and slots follow their own timezone (users.timezone).
        with user_timezone(tz_name):
            user_now = now.astimezone(get_tz())
            for d in (user_now.date() - timedelta(days=1), user_now.date()):
                try:
                    stats = process_day(uid, d, user_now)
                except Exception:
                    db.session.rollback()
                    log.exception("Scheduler processing failed for user %s on %s", uid, d)
                    continue
                for k, v in stats.items():
                    totals[k] = totals.get(k, 0) + v
    _status["last_reconcile"] = now.isoformat(timespec="seconds")
    _status["last_result"] = totals
    return totals


# ---------------------------------------------------------------- APScheduler wiring

def _job(app: Flask, name: str):
    with app.app_context():
        try:
            with run_lock() as acquired:
                if not acquired:
                    log.debug("Scheduler job %s skipped: another process is running it", name)
                    return
                result = reconcile()
            log.info("Scheduler job %s done: %s", name, {k: v for k, v in result.items() if v})
        except Exception:
            log.exception("Scheduler job %s failed", name)
        finally:
            db.session.remove()


@contextmanager
def run_lock():
    """Non-blocking cross-process lock for one scheduler run; yields True if this process got it.
    Held on a dedicated connection (session-level lock) and always released afterwards."""
    conn = db.engine.connect()
    acquired = False
    try:
        if conn.dialect.name == "postgresql":
            acquired = bool(conn.execute(text("SELECT pg_try_advisory_lock(hashtext(:n))"),
                                         {"n": LOCK_NAME}).scalar())
        else:
            acquired = conn.execute(text("SELECT GET_LOCK(:n, 0)"), {"n": LOCK_NAME}).scalar() == 1
        conn.commit()
        yield acquired
    finally:
        try:
            if acquired:
                unlock = ("SELECT pg_advisory_unlock(hashtext(:n))" if conn.dialect.name == "postgresql"
                          else "SELECT RELEASE_LOCK(:n)")
                conn.execute(text(unlock), {"n": LOCK_NAME})
                conn.commit()
        finally:
            conn.close()


def _should_skip() -> str | None:
    # Skip for CLI commands such as `flask db upgrade`.
    if os.path.basename(sys.argv[0]).lower().startswith("flask") and len(sys.argv) > 1 and sys.argv[1] != "run":
        return "cli command"
    # With the Werkzeug reloader, only the child process (WERKZEUG_RUN_MAIN=true) runs the scheduler.
    if os.environ.get("FLASK_RELOAD", "false").lower() == "true" and os.environ.get("WERKZEUG_RUN_MAIN") != "true":
        return "reloader parent process"
    return None


def start_scheduler(app: Flask):
    global _scheduler
    if _scheduler is not None:
        return _scheduler
    reason = _should_skip()
    if reason:
        _status["reason"] = f"not started: {reason}"
        return None
    with app.app_context():
        tz = get_tz()
    from apscheduler.schedulers.background import BackgroundScheduler

    start_h = app.config["TRACKING_START_HOUR"]
    end_h = app.config["TRACKING_END_HOUR"]
    sched = BackgroundScheduler(timezone=tz, job_defaults={"coalesce": True, "max_instances": 1,
                                                           "misfire_grace_time": 600})
    sched.add_job(_job, "cron", hour=start_h, minute=0, args=[app, "daily_goal"], id="daily_goal",
                  replace_existing=True)
    sched.add_job(_job, "cron", hour=f"{start_h + 1}-{end_h}", minute=0, second=5, args=[app, "hourly_checkin"],
                  id="hourly_checkin", replace_existing=True)
    sched.add_job(_job, "cron", hour=end_h, minute=1, args=[app, "daily_closure"], id="daily_closure",
                  replace_existing=True)
    sched.add_job(_job, "cron", hour=FINALIZE_AT.hour, minute=FINALIZE_AT.minute, args=[app, "finalize_day"],
                  id="finalize_day", replace_existing=True)
    # Users in another timezone (users.timezone) reach 09:00 / the hour / 23:30 at different server times:
    # reconcile() processes every user in their own zone, so a run on every hour and half hour serves them
    # without delay (idempotent; the jobs above keep the default-timezone timeline exactly as before).
    sched.add_job(_job, "cron", minute="0,30", second=20, args=[app, "user_timezones"], id="user_timezones",
                  replace_existing=True)
    sched.add_job(_job, "interval", minutes=15, args=[app, "recovery"], id="recovery", replace_existing=True)
    sched.add_job(_job, "date", run_date=datetime.now(tz) + timedelta(seconds=5), args=[app, "startup_recovery"],
                  id="startup_recovery", replace_existing=True)
    sched.start()
    _scheduler = sched
    _status.update(running=True, reason=None)
    log.info("Scheduler started (timezone=%s)", tz)
    return sched


def status() -> dict:
    jobs = []
    if _scheduler:
        jobs = [{"id": j.id, "next_run": j.next_run_time.isoformat() if j.next_run_time else None}
                for j in _scheduler.get_jobs()]
    return {**_status, "jobs": jobs, "timezone": current_app.config["TIMEZONE"],
            "tracking_window": f"{current_app.config['TRACKING_START_HOUR']:02d}:00-"
                               f"{current_app.config['TRACKING_END_HOUR']:02d}:00"}

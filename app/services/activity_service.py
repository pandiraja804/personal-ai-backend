"""Module 3 – daily goals, hourly check-ins, AI classification, missed check-ins, corrections."""
import logging
import re
from datetime import date, datetime, time, timedelta

from flask import current_app
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from ..extensions import db
from ..models import ActivityLog, CheckinSlot, DailyGoal, ScheduleItem
from ..models.activity import ACTIVITY_CATEGORIES, CATEGORY_LABELS, GOAL_STATUSES
from ..utils.datetime_utils import now_local, today_local, utcnow_naive
from ..utils.errors import AIServiceError, ConflictError, NotFoundError, ValidationError
from ..utils.validators import parse_date, parse_time
from . import ai_service, schedule_service

log = logging.getLogger(__name__)

USER_CATEGORIES = tuple(c for c in ACTIVITY_CATEGORIES if c != "missed_checkin")
MAX_GOALS_PER_DAY = 10


def tracking_hours() -> tuple[int, int]:
    return current_app.config["TRACKING_START_HOUR"], current_app.config["TRACKING_END_HOUR"]


# ---------------------------------------------------------------- slots (persistent scheduler state)

def ensure_slots(user_id: int, d: date) -> list[CheckinSlot]:
    """Idempotently create the day's expected prompts."""
    start_h, end_h = tracking_hours()
    wanted = [("daily_goal", time(start_h), time(start_h, 30))]
    wanted += [("hourly", time(h), time(h + 1)) for h in range(start_h, end_h)]
    wanted += [("closure", time(end_h), time(end_h, 30))]
    existing = {(s.slot_type, s.start_time): s for s in db.session.scalars(
        select(CheckinSlot).where(CheckinSlot.user_id == user_id, CheckinSlot.slot_date == d))}
    for st, a, b in wanted:
        if (st, a) not in existing:
            s = CheckinSlot(user_id=user_id, slot_date=d, slot_type=st, start_time=a, end_time=b)
            db.session.add(s)
            existing[(st, a)] = s
    try:
        db.session.commit()
    except IntegrityError:  # concurrent creator won; reload
        db.session.rollback()
        return ensure_slots(user_id, d)
    return sorted(existing.values(), key=lambda s: (s.start_time, s.slot_type))


def get_slot(user_id: int, d: date, slot_type: str, start: time) -> CheckinSlot | None:
    return db.session.scalar(select(CheckinSlot).where(
        CheckinSlot.user_id == user_id, CheckinSlot.slot_date == d, CheckinSlot.slot_type == slot_type,
        CheckinSlot.start_time == start))


def slots_for_date(user_id: int, d: date) -> list[dict]:
    return [s.to_dict() for s in ensure_slots(user_id, d)]


# ---------------------------------------------------------------- goals

def create_goals(user_id: int, goals, d: date | None = None, source: str = "api") -> list[DailyGoal]:
    d = d or today_local()
    if not isinstance(goals, list) or not goals:
        raise ValidationError("'goals' must be a non-empty list.")
    existing = db.session.scalar(select(func.count()).select_from(DailyGoal).where(
        DailyGoal.user_id == user_id, DailyGoal.goal_date == d))
    if existing + len(goals) > MAX_GOALS_PER_DAY:
        raise ValidationError(f"At most {MAX_GOALS_PER_DAY} goals per day.")
    parsed = []
    for g in goals:  # validate everything before writing anything
        text, priority = (g.get("goal"), g.get("priority", 3)) if isinstance(g, dict) else (g, 3)
        if not isinstance(text, str) or not text.strip() or len(text.strip()) > 500:
            raise ValidationError("Each goal must be a 1-500 character string.")
        if not isinstance(priority, int) or not 1 <= priority <= 5:
            raise ValidationError("'priority' must be an integer 1-5.")
        parsed.append((text.strip(), priority))
    ensure_slots(user_id, d)  # commits; must run before goals are added to the session
    created = []
    for text, priority in parsed:
        # Case-insensitive on every database (MySQL's collation already was; PostgreSQL is not).
        dup = db.session.scalar(select(DailyGoal).where(DailyGoal.user_id == user_id, DailyGoal.goal_date == d,
                                                        func.lower(DailyGoal.goal_text) == text.lower()))
        if dup or any(c.goal_text.lower() == text.lower() for c in created):
            continue
        goal = DailyGoal(user_id=user_id, goal_date=d, goal_text=text, priority=priority, source=source)
        db.session.add(goal)
        created.append(goal)
    start_h, _ = tracking_hours()
    slot = get_slot(user_id, d, "daily_goal", time(start_h))
    if slot and slot.status != "completed":
        slot.status, slot.completed_at = "completed", utcnow_naive()
    db.session.commit()
    return created


def get_goals(user_id: int, d: date) -> list[dict]:
    rows = db.session.scalars(select(DailyGoal).where(DailyGoal.user_id == user_id, DailyGoal.goal_date == d)
                              .order_by(DailyGoal.priority.desc(), DailyGoal.id)).all()
    return [g.to_dict() for g in rows]


def _get_goal(user_id, goal_id) -> DailyGoal:
    g = db.session.get(DailyGoal, goal_id)
    if not g or g.user_id != user_id:
        raise NotFoundError(f"Goal {goal_id} not found.")
    return g


def update_goal(user_id: int, goal_id: int, data: dict) -> DailyGoal:
    g = _get_goal(user_id, goal_id)
    if "status" in data:
        if data["status"] not in GOAL_STATUSES:
            raise ValidationError(f"'status' must be one of {', '.join(GOAL_STATUSES)}.")
        g.status = data["status"]
    if "goal" in data:
        if not isinstance(data["goal"], str) or not data["goal"].strip() or len(data["goal"]) > 500:
            raise ValidationError("'goal' must be a 1-500 character string.")
        g.goal_text = data["goal"].strip()
    if "priority" in data:
        if not isinstance(data["priority"], int) or not 1 <= data["priority"] <= 5:
            raise ValidationError("'priority' must be an integer 1-5.")
        g.priority = data["priority"]
    db.session.commit()
    return g


def delete_goal(user_id: int, goal_id: int) -> None:
    db.session.delete(_get_goal(user_id, goal_id))
    db.session.commit()


# ---------------------------------------------------------------- classification

_KEYWORDS = [
    ("distraction", r"\b(youtube|instagram|insta|facebook|twitter|reels?|scroll\w*|netflix|binge|gaming|"
                    r"played games?|social media|wasted|timepass|distracted|whatsapp chat\w*)\b"),
    ("break", r"\b(lunch|breakfast|dinner|snack|tea|coffee|break|rest\w*|nap|power nap|stretch\w*|walk|"
              r"saapadu|sapadu|saapten|relax\w*)\b"),
    ("learning", r"\b(learn\w*|stud(y|ied|ying)|course|tutorial|lecture|read(ing)? (a |the )?(book|docs|"
                 r"documentation|article)|practi[cs]\w*|padichen|kathukitten|udemy|coursera|leetcode)\b"),
    ("personal_activity", r"\b(family|shopping|bank|doctor|hospital|errand\w*|bath|shower|cook\w*|clean\w*|"
                          r"call(ed)? (my )?(mom|dad|amma|appa|wife|husband)|pick(ed)? up|groceries|prayer|pooja)\b"),
    ("productive_work", r"\b(work\w*|cod(e|ing|ed)|develop\w*|implement\w*|meeting|fix\w*|bug\w*|debug\w*|api|"
                        r"test\w*|deploy\w*|review\w*|design\w*|document\w*|email\w*|client|project|task|"
                        r"angular|python|sql|refactor\w*|wrote|writing)\b"),
]


def keyword_classify(text: str) -> tuple[str, float]:
    t = text.lower()
    for cat, pat in _KEYWORDS:
        if re.search(pat, t):
            return cat, 0.5
    return "unclassified", 0.0


_AI_PROMPT = """Classify what the user did during a past hour of their workday.
Categories:
- productive_work: job/project work, coding, meetings, planned tasks.
- learning: studying, courses, tutorials, reading to learn, practice.
- distraction: UNPLANNED time loss (social media scrolling, aimless browsing, entertainment during work time).
- break: intentional rest, meals, tea/coffee, short walks, naps. A break is NOT a distraction.
- personal_activity: errands, family, chores, health, personal calls.
- unclassified: too vague to tell.
{planned}
Return {{"category": "...", "description": "one short neutral sentence summarising the activity",
"confidence": 0..1, "matches_plan": true|false|null}}. Use null for matches_plan when no plan was given."""


def classify_activity(text: str, planned: str | None) -> dict:
    ai = ai_service.get_ai()
    kw_cat, _ = keyword_classify(text)
    if ai.is_available():
        planned_txt = f"Planned activity for this hour: {planned}" if planned else "No planned activity for this hour."
        try:
            data = ai.chat_json(_AI_PROMPT.format(planned=planned_txt), [{"role": "user", "content": text}])
            cat = str(data.get("category", "")).lower().strip()
            if cat in USER_CATEGORIES:
                try:
                    conf = max(0.0, min(1.0, float(data.get("confidence", 0.7))))
                except (TypeError, ValueError):
                    conf = 0.7
                # Guardrail: never mark a plain break as distraction.
                if cat == "distraction" and kw_cat == "break":
                    cat, conf = "break", min(conf, 0.6)
                mp = data.get("matches_plan")
                return {"category": cat, "description": str(data.get("description") or "")[:500] or None,
                        "confidence": conf, "matches_plan": mp if isinstance(mp, bool) and planned else None,
                        "source": "ai"}
        except AIServiceError as exc:
            log.warning("AI activity classification failed, using keywords: %s", exc.message)
    cat, conf = keyword_classify(text)
    return {"category": cat, "description": None, "confidence": conf,
            "matches_plan": _keyword_match(text, planned), "source": "fallback"}


def _keyword_match(text: str, planned: str | None) -> bool | None:
    if not planned:
        return None
    words = {w for w in re.findall(r"\w{4,}", planned.lower())}
    return bool(words & set(re.findall(r"\w{4,}", text.lower()))) if words else None


# ---------------------------------------------------------------- check-ins

def resolve_slot_start(d: date | None, start: time | None) -> tuple[date, time]:
    """Default: the most recently finished tracking hour."""
    start_h, end_h = tracking_hours()
    now = now_local()
    if start is None:
        d = d or now.date()
        if d < now.date():
            raise ValidationError("'start_time' is required for a past date.")
        end_hour = min(now.hour, end_h)
        if end_hour - 1 < start_h:
            raise ValidationError("No tracking hour has finished yet today (tracking starts at "
                                  f"{start_h:02d}:00). Specify 'start_time' if needed.")
        start = time(end_hour - 1)
    d = d or now.date()
    if start.minute != 0 or not start_h <= start.hour < end_h:
        raise ValidationError(f"'start_time' must be on the hour between {start_h:02d}:00 and {end_h - 1:02d}:00.")
    slot_start_dt = datetime.combine(d, start, tzinfo=now.tzinfo)
    if slot_start_dt > now:
        raise ValidationError("Cannot check in for a future hour.")
    if d < now.date() - timedelta(days=7):
        raise ValidationError("Check-ins older than 7 days cannot be submitted; use correction instead.")
    return d, start


def _planned_for(user_id: int, d: date, start: time, end: time):
    items = [i for i in schedule_service.items_for_date(user_id, d) if i.start_time < end and i.end_time > start]
    return items[0] if items else None


def submit_checkin(user_id: int, response, d: date | None = None, start: time | None = None,
                   source: str = "api") -> ActivityLog:
    if not isinstance(response, str) or not response.strip():
        raise ValidationError("'response' is required and must be a non-empty string.")
    response = response.strip()
    if len(response) > 2000:
        raise ValidationError("'response' must be at most 2000 characters.")
    d, start = resolve_slot_start(d, start)
    end = time(start.hour + 1)
    ensure_slots(user_id, d)

    existing = db.session.scalar(select(ActivityLog).where(
        ActivityLog.user_id == user_id, ActivityLog.activity_date == d, ActivityLog.start_time == start))
    if existing and existing.category != "missed_checkin":
        raise ConflictError(f"A check-in already exists for {d} {start:%H:%M}-{end:%H:%M}. "
                            "Use PUT /api/v1/activities/<id> to correct it.", {"activity_id": existing.id})

    planned = _planned_for(user_id, d, start, end)
    cls = classify_activity(response, planned.activity if planned else None)
    if existing:  # late check-in replacing a missed one
        _push_revision(existing, "late check-in replaced missed check-in")
        log_row = existing
    else:
        log_row = ActivityLog(user_id=user_id, activity_date=d, start_time=start, end_time=end)
        db.session.add(log_row)
    log_row.user_response = response
    log_row.category = cls["category"]
    log_row.ai_description = cls["description"]
    log_row.ai_confidence = cls["confidence"]
    log_row.classification_source = cls["source"]
    log_row.schedule_item_id = planned.id if planned else None
    log_row.matches_plan = cls["matches_plan"]
    log_row.submitted_at = utcnow_naive()
    try:
        db.session.flush()
    except IntegrityError:
        db.session.rollback()
        raise ConflictError("A check-in for this hour was just submitted.")
    slot = get_slot(user_id, d, "hourly", start)
    if slot:
        slot.status, slot.completed_at, slot.activity_log_id = "completed", utcnow_naive(), log_row.id
    db.session.commit()
    return log_row


def _push_revision(row: ActivityLog, reason: str | None) -> None:
    history = list(row.revision_history or [])
    history.append({"at": utcnow_naive().isoformat(timespec="seconds") + "Z", "reason": reason,
                    "category": row.category, "user_response": row.user_response,
                    "ai_description": row.ai_description, "classification_source": row.classification_source})
    row.revision_history = history


def get_activity(user_id: int, activity_id: int) -> ActivityLog:
    row = db.session.get(ActivityLog, activity_id)
    if not row or row.user_id != user_id:
        raise NotFoundError(f"Activity {activity_id} not found.")
    return row


def correct_activity(user_id: int, activity_id: int, data: dict) -> ActivityLog:
    row = get_activity(user_id, activity_id)
    category = data.get("category")
    response = data.get("user_response")
    description = data.get("ai_description", data.get("description"))
    if category is None and response is None and description is None:
        raise ValidationError("Provide at least one of: category, user_response, description.")
    if category is not None and category not in USER_CATEGORIES:
        raise ValidationError(f"'category' must be one of {', '.join(USER_CATEGORIES)}.")
    if response is not None and (not isinstance(response, str) or not response.strip() or len(response) > 2000):
        raise ValidationError("'user_response' must be a 1-2000 character string.")
    reason = data.get("reason")
    if reason is not None and (not isinstance(reason, str) or len(reason) > 500):
        raise ValidationError("'reason' must be a string of at most 500 characters.")

    _push_revision(row, reason or "user correction")
    if response is not None:
        row.user_response = response.strip()
        if category is None:  # re-classify the new text
            planned = db.session.get(ScheduleItem, row.schedule_item_id) if row.schedule_item_id else None
            cls = classify_activity(row.user_response, planned.activity if planned else None)
            row.category, row.ai_description, row.ai_confidence = cls["category"], cls["description"], cls["confidence"]
            row.classification_source, row.matches_plan = cls["source"], cls["matches_plan"]
    if category is not None:
        row.category, row.classification_source, row.ai_confidence = category, "user", 1.0
    if description is not None:
        row.ai_description = str(description).strip()[:500] or None
    row.is_corrected = True
    slot = get_slot(user_id, row.activity_date, "hourly", row.start_time)
    if slot and slot.status == "missed" and row.category != "missed_checkin":
        slot.status, slot.completed_at, slot.activity_log_id = "completed", utcnow_naive(), row.id
    db.session.commit()
    return row


# ---------------------------------------------------------------- missed check-ins

def mark_missed(user_id: int, d: date, cutoff: time, only_prompted: bool = False) -> list[ActivityLog]:
    """Close hourly slots that ended at/before `cutoff` with no check-in. Idempotent.

    only_prompted=True (used by the scheduler) leaves never-prompted slots (e.g. backend downtime)
    as 'pending' = unknown time, rather than recording them as missed check-ins."""
    ensure_slots(user_id, d)
    created = []
    statuses = ("prompted",) if only_prompted else ("pending", "prompted")
    open_slots = db.session.scalars(select(CheckinSlot).where(
        CheckinSlot.user_id == user_id, CheckinSlot.slot_date == d, CheckinSlot.slot_type == "hourly",
        CheckinSlot.status.in_(statuses), CheckinSlot.end_time <= cutoff)).all()
    for slot in open_slots:
        existing = db.session.scalar(select(ActivityLog).where(
            ActivityLog.user_id == user_id, ActivityLog.activity_date == d, ActivityLog.start_time == slot.start_time))
        if existing:
            slot.status, slot.activity_log_id = "completed", existing.id
            continue
        planned = _planned_for(user_id, d, slot.start_time, slot.end_time)
        row = ActivityLog(user_id=user_id, activity_date=d, start_time=slot.start_time, end_time=slot.end_time,
                          category="missed_checkin", classification_source="system",
                          ai_description="No check-in was received for this hour.",
                          schedule_item_id=planned.id if planned else None)
        db.session.add(row)
        db.session.flush()
        slot.status, slot.activity_log_id = "missed", row.id
        created.append(row)
    db.session.commit()
    return created


# ---------------------------------------------------------------- queries

def activities_for_date(user_id: int, d: date) -> list[ActivityLog]:
    return db.session.scalars(select(ActivityLog).where(ActivityLog.user_id == user_id, ActivityLog.activity_date == d)
                              .order_by(ActivityLog.start_time)).all()


def activities_in_range(user_id: int, start: date, end: date, category: str | None = None,
                        limit: int = 500, offset: int = 0) -> tuple[list[ActivityLog], int]:
    if end < start:
        raise ValidationError("end_date must be on or after start_date.")
    q = select(ActivityLog).where(ActivityLog.user_id == user_id, ActivityLog.activity_date.between(start, end))
    if category:
        if category not in ACTIVITY_CATEGORIES:
            raise ValidationError(f"'category' must be one of {', '.join(ACTIVITY_CATEGORIES)}.")
        q = q.where(ActivityLog.category == category)
    total = db.session.scalar(select(func.count()).select_from(q.subquery()))
    rows = db.session.scalars(q.order_by(ActivityLog.activity_date.desc(), ActivityLog.start_time.desc())
                              .limit(limit).offset(offset)).all()
    return list(rows), total


def daily_view(user_id: int, d: date) -> dict:
    acts = activities_for_date(user_id, d)
    return {"date": d.isoformat(), "goals": get_goals(user_id, d), "activities": [a.to_dict() for a in acts],
            "slots": slots_for_date(user_id, d), "categories": CATEGORY_LABELS}


def pending_checkins(user_id: int, d: date | None = None) -> list[dict]:
    """Finished hourly slots still waiting for a response."""
    now = now_local()
    d = d or now.date()
    ensure_slots(user_id, d)
    rows = db.session.scalars(select(CheckinSlot).where(
        CheckinSlot.user_id == user_id, CheckinSlot.slot_date == d, CheckinSlot.slot_type == "hourly",
        CheckinSlot.status.in_(("pending", "prompted"))).order_by(CheckinSlot.start_time)).all()
    if d == now.date():
        rows = [s for s in rows if s.end_time <= now.time()]
    return [s.to_dict() for s in rows]

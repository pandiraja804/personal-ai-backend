"""Module 4 – AI Schedule Assistant.

Answers schedule questions strictly from database records and performs chat-driven schedule
changes through a propose -> confirm -> apply flow (PendingAction). The model only phrases replies.
"""
import re
from datetime import date, datetime, time, timedelta

from sqlalchemy import func, select

from ..extensions import db
from ..models import PendingAction, ScheduleItem
from ..utils.date_extraction import long_label
from ..utils.datetime_utils import fmt_time_12h, now_local, today_local, utcnow_naive, week_bounds
from ..utils.errors import AppError, ConflictError, NotFoundError, ValidationError
from ..utils.validators import parse_date, parse_time
from . import schedule_service
from .chat_service import CONFIRMATION_HOOK, HandlerResult, register_intent

PENDING_TTL_MINUTES = 15

_YES = re.compile(r"^\s*(yes|y|yeah|yep|ok|okay|sure|confirm(ed)?|do it|go ahead|apply|proceed|haan|aama|aamaa|"
                  r"ama|seri|sari|correct|yes please|ok pannu|pannu)\b[\s.!]*$", re.I)
_NO = re.compile(r"^\s*(no|n|nope|cancel|don'?t|do not|stop|vendam|venam|illa|illai|leave it|never ?mind)\b[\s.!]*$",
                 re.I)


# ---------------------------------------------------------------- read-side helpers

def _line(i: ScheduleItem, timing: str | None = None) -> str:
    s = f"- {fmt_time_12h(i.start_time)} to {fmt_time_12h(i.end_time)}: {i.activity}"
    if i.is_revised:
        s += f" (revised; originally {fmt_time_12h(i.original_start_time)}-{fmt_time_12h(i.original_end_time)}"
        s += f" {i.original_activity})" if i.original_activity != i.activity else ")"
    if timing:
        s += f" [{timing}]"
    return s


def plan_for_day(user_id: int, d: date) -> dict:
    ov = schedule_service.day_overview(user_id, d)
    completed = [i for i in ov["items"] if i["timing"] in ("past", "completed")]
    pending = [i for i in ov["items"] if i["timing"] in ("current", "upcoming")]
    return {**ov, "completed_or_past": completed, "pending": pending}


def current_activity(user_id: int) -> dict:
    now = now_local()
    cur = schedule_service.items_at(user_id, now.date(), now.time())
    nxt = schedule_service.next_items(user_id, now, 1)
    return {"now": now.isoformat(timespec="minutes"), "current": [i.to_dict() for i in cur],
            "next": nxt[0].to_dict() if nxt else None,
            "has_schedule_today": bool(schedule_service.items_for_date(user_id, now.date()))}


def next_activity(user_id: int, limit: int = 1) -> dict:
    now = now_local()
    return {"now": now.isoformat(timespec="minutes"),
            "next": [i.to_dict() for i in schedule_service.next_items(user_id, now, limit)]}


def _t(t) -> str:
    return t.strftime("%I:%M %p")  # "09:00 AM"


def _day_label(d: date) -> str:
    today = today_local()
    if d == today:
        return f"today ({long_label(d)})"
    if d == today + timedelta(days=1):
        return f"tomorrow ({long_label(d)})"
    return long_label(d)


def _plan_text(items: list[ScheduleItem]) -> str:
    """Deterministic, database-only listing (used when the AI is unavailable)."""
    return "\n\n".join(f"{_t(i.start_time)} – {_t(i.end_time)}\n{i.activity}" for i in items)


def _window(cls) -> dict | None:
    ent = (cls or {}).get("entities", {})
    if not (ent.get("window_start") and ent.get("window_end")):
        return None
    return {"name": ent.get("window_name", "custom"), "start": parse_time(ent["window_start"]),
            "end": parse_time(ent["window_end"]), "label": ent.get("window_label") or
            f"{ent['window_start']} – {ent['window_end']}"}


def _day_facts(user_id: int, d: date, label: str, window: dict | None = None) -> tuple[str, dict, str]:
    ov = schedule_service.day_overview(user_id, d)
    if window:
        # Overlap filter in SQL: start_time < window_end AND end_time > window_start (night wraps midnight).
        items = schedule_service.items_overlapping(user_id, d, window["start"], window["end"])
        keep = {i.id for i in items}
        ov = {**ov, "items": [i for i in ov["items"] if i["id"] in keep], "has_schedule": bool(items)}
        label = f"{label} – {window['label']}"
    else:
        items = schedule_service.items_for_date(user_id, d)
    if not items:
        facts = (f"NO ACTIVITIES FOUND for {label}. Tell the user there are no schedule entries for that "
                 f"{'time period' if window else 'date'}. Do NOT invent a plan.")
        return facts, ov, f"You have no activities scheduled for {label}."
    timings = {i["id"]: i["timing"] for i in ov["items"]}
    lines = [_line(i, timings.get(i.id) if d == today_local() else None) for i in items]
    facts = (f"Schedule for {label} ({len(items)} activities), current time {now_local():%I:%M %p}:\n"
             + "\n".join(lines))
    total = f"Total: {len(items)} {'activity' if len(items) == 1 else 'activities'}."
    fallback = f"Your plan for {label}:\n\n{_plan_text(items)}\n\n{total}"
    return facts, ov, fallback


def _date_problem(cls) -> HandlerResult | None:
    err = (cls or {}).get("entities", {}).get("date_error")
    if not err:
        return None
    msg = (f"I couldn't understand the date you asked about: {err} Please use a format like "
           "\"Dec 7 2026\", \"7 December 2026\", \"2026-12-07\" or \"07-12-2026\".")
    return HandlerResult(facts=msg + " Do NOT assume today's date.", fallback_reply=msg,
                         data={"date_error": err})


def _with_assumption(result: HandlerResult, cls) -> HandlerResult:
    note = (cls or {}).get("entities", {}).get("date_assumption")
    if note:
        result.fallback_reply = f"(Note: {note}.)\n\n{result.fallback_reply}"
        result.facts = f"Mention briefly that {note}.\n{result.facts}"
    return result


def _day_plan(user_id: int, d: date, cls) -> HandlerResult:
    window = _window(cls)
    facts, ov, fb = _day_facts(user_id, d, _day_label(d), window)
    data = {"schedule": ov, "requested_date": d.isoformat()}
    if window:
        data["time_window"] = {"name": window["name"], "start": window["start"].strftime("%H:%M"),
                               "end": window["end"].strftime("%H:%M"), "label": window["label"]}
    return _with_assumption(HandlerResult(
        facts=facts, data=data, fallback_reply=fb,
        extra_instructions="List every activity in CONTEXT with its exact time and name (do not add activities "
                           "outside the requested period) and end with the total number of activities."), cls)


# ---------------------------------------------------------------- chat handlers (read)

@register_intent("TODAY_PLAN")
def _today(user_id, session_id, message, cls, language):
    """Plan for one day: the date the user asked about, or today only when no date was mentioned."""
    problem = _date_problem(cls)
    if problem:
        return problem
    d = _entity_date(cls)
    if d is None:
        d = today_local()  # no date mentioned at all ("what is my plan?") -> today
    return _day_plan(user_id, d, cls)


@register_intent("TOMORROW_PLAN")
def _tomorrow(user_id, session_id, message, cls, language):
    problem = _date_problem(cls)
    if problem:
        return problem
    return _day_plan(user_id, _entity_date(cls) or today_local() + timedelta(days=1), cls)


@register_intent("WEEK_PLAN")
def _week(user_id, session_id, message, cls, language):
    problem = _date_problem(cls)
    if problem:
        return problem
    ent = cls.get("entities", {})
    try:
        if ent.get("start_date") and ent.get("end_date"):
            start, end = parse_date(ent["start_date"]), parse_date(ent["end_date"])
        else:
            start, end = week_bounds(_entity_date(cls) or today_local())
        items = schedule_service.items_in_range(user_id, start, end)
    except ValidationError as exc:
        msg = f"I can't show that range: {exc.message}"
        return HandlerResult(facts=msg, fallback_reply=msg, data={"date_error": exc.message})
    span = f"{long_label(start)} – {long_label(end)}"
    if not items:
        msg = f"You have no activities scheduled from {span}."
        return HandlerResult(facts=msg + " Do NOT invent a plan.", fallback_reply=msg,
                             data={"week": {"start": start.isoformat(), "end": end.isoformat(), "items": []}})
    by_day: dict = {}
    for i in items:
        by_day.setdefault(i.schedule_date, []).append(i)
    facts = "\n".join(f"{long_label(d)}:\n" + "\n".join(_line(i) for i in its) for d, its in sorted(by_day.items()))
    text = "\n\n".join(f"{long_label(d)} ({len(its)})\n" + "\n".join(
        f"  {_t(i.start_time)} – {_t(i.end_time)}  {i.activity}" for i in its) for d, its in sorted(by_day.items()))
    total = f"Total: {len(items)} activities on {len(by_day)} day{'s' if len(by_day) != 1 else ''}."
    return HandlerResult(facts=f"Schedule from {span} ({len(items)} activities):\n{facts}",
                         data={"week": {"start": start.isoformat(), "end": end.isoformat(),
                                        "items": [i.to_dict() for i in items]}},
                         fallback_reply=f"Your schedule from {span}:\n\n{text}\n\n{total}",
                         extra_instructions="Give a compact day-by-day overview and the total number of activities.")


@register_intent("CURRENT_ACTIVITY")
def _current(user_id, session_id, message, cls, language):
    if cls.get("entities", {}).get("time"):
        return _at_time(user_id, session_id, message, cls, language)
    info = current_activity(user_id)
    now = now_local()
    if not info["has_schedule_today"]:
        msg = "There is no schedule for today, so I can't tell what you planned for now."
        return HandlerResult(facts=f"NO SCHEDULE FOUND for today. {msg} Do NOT invent one.", data=info,
                             fallback_reply=msg)
    if info["current"]:
        cur = "; ".join(f"{c['activity']} ({c['start_time']}-{c['end_time']})" for c in info["current"])
        facts = f"Now ({now:%I:%M %p}) the schedule says: {cur}."
        fb = f"Right now your schedule says: {cur}."
    else:
        facts = f"Nothing is scheduled right now ({now:%I:%M %p})."
        fb = "Nothing is scheduled right now."
    if info["next"]:
        n = info["next"]
        facts += f" Next: {n['activity']} at {n['start_time']} on {n['date']}."
        fb += f" Next up: {n['activity']} at {n['start_time']}."
    return HandlerResult(facts=facts, data=info, fallback_reply=fb,
                         extra_instructions="Tell the user what to do now in an encouraging way.")


@register_intent("SCHEDULE_QUERY_TIME")
def _at_time(user_id, session_id, message, cls, language):
    ent = cls.get("entities", {})
    try:
        t = parse_time(ent["time"]) if ent.get("time") else now_local().time()
    except ValidationError:
        t = now_local().time()
    problem = _date_problem(cls)
    if problem:
        return problem
    d = _entity_date(cls) or today_local()  # "what at 1 PM?" without a date means today
    items = schedule_service.items_at(user_id, d, t)
    when = f"{fmt_time_12h(t)} on {d:%A %d %b}"
    if not schedule_service.items_for_date(user_id, d):
        msg = f"There is no schedule for {d:%d %b}, so nothing is planned at {fmt_time_12h(t)}."
        return HandlerResult(facts=f"NO SCHEDULE FOUND for {d}. {msg} Do NOT invent one.", fallback_reply=msg)
    if items:
        desc = "; ".join(f"{i.activity} ({fmt_time_12h(i.start_time)} to {fmt_time_12h(i.end_time)})" for i in items)
        facts = f"At {when}, the uploaded schedule says: {desc}."
        fb = f"Your schedule says {desc} at {fmt_time_12h(t)}."
    else:
        facts = f"Nothing is scheduled at {when}."
        fb = facts
    return HandlerResult(facts=facts, fallback_reply=fb,
                         data={"date": d.isoformat(), "time": t.strftime("%H:%M"), "items": [i.to_dict() for i in items]},
                         extra_instructions="Answer what they should be doing at that time; add a short friendly nudge "
                                            "(e.g. 'Go and have your lunch!').")


@register_intent("NEXT_ACTIVITY")
def _next(user_id, session_id, message, cls, language):
    ent = cls.get("entities", {})
    if ent.get("after_date") and ent.get("after_time"):  # follow-up: "anything after that?"
        ad, at = parse_date(ent["after_date"]), parse_time(ent["after_time"])
        rows = schedule_service.next_items(user_id, limit=3, after_date=ad, after_time=at)
        info = {"now": now_local().isoformat(timespec="minutes"), "next": [i.to_dict() for i in rows],
                "after": {"date": ad.isoformat(), "time": at.strftime("%H:%M")}}
        if not rows:
            msg = f"There's nothing scheduled after {fmt_time_12h(at)} on {long_label(ad)}."
            return HandlerResult(facts=msg + " Do NOT invent one.", data=info, fallback_reply=msg)
        n = rows[0]
        same_day = " the same day" if n.schedule_date == ad else f" on {long_label(n.schedule_date)}"
        msg = f"After that, you have {n.activity} ({fmt_time_12h(n.start_time)} – {fmt_time_12h(n.end_time)}){same_day}."
        return HandlerResult(facts=msg, data=info, fallback_reply=msg)
    info = next_activity(user_id, 3)
    if not info["next"]:
        msg = "There are no upcoming schedule entries."
        return HandlerResult(facts=msg + " Do NOT invent one.", data=info, fallback_reply=msg)
    n = info["next"][0]
    facts = "Upcoming entries: " + "; ".join(f"{x['date']} {x['start_time']}-{x['end_time']} {x['activity']}"
                                             for x in info["next"])
    when = "today" if n["date"] == today_local().isoformat() else f"on {long_label(parse_date(n['date']))}"
    return HandlerResult(facts=facts, data=info,
                         fallback_reply=f"Your next task is {n['activity']} at {fmt_time_12h(parse_time(n['start_time']))} {when}.",
                         extra_instructions="Focus on the very next task.")


def _entity_date(cls) -> date | None:
    """The date the user asked about, or None if no date was mentioned.
    Unparseable dates never reach here: intent_service.apply_date_reference turns them into `date_error`."""
    v = (cls or {}).get("entities", {}).get("date")
    return parse_date(v) if v else None


# ---------------------------------------------------------------- schedule changes via chat

def _words(s: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]{3,}", (s or "").lower())}


def find_target_items(user_id: int, d: date, activity_hint: str | None, time_hint: str | None) -> list[ScheduleItem]:
    items = schedule_service.items_for_date(user_id, d)
    if not items:
        return []
    if time_hint:
        try:
            t = parse_time(time_hint)
            by_time = [i for i in items if i.start_time == t] or [i for i in items if i.start_time <= t < i.end_time]
            if by_time and not activity_hint:
                return by_time
        except ValidationError:
            pass
    if not activity_hint:
        return []
    hint = _words(activity_hint)
    scored = []
    for i in items:
        score = len(hint & _words(i.activity))
        if activity_hint.lower() in i.activity.lower() or i.activity.lower() in activity_hint.lower():
            score += 2
        if score:
            scored.append((score, i))
    if not scored:
        return []
    best = max(s for s, _ in scored)
    return [i for s, i in scored if s == best]


def propose_change(user_id: int, session_id: int | None, entities: dict, message: str = "") -> dict:
    """Validate and store a pending change. Returns {status, ...}; never modifies the schedule."""
    d = None
    if entities.get("date"):
        d = parse_date(entities["date"])
    d = d or today_local()
    candidates = find_target_items(user_id, d, entities.get("activity"), entities.get("time"))
    if not candidates and entities.get("window_start") and entities.get("window_end"):
        # "cancel my evening activity": no name given -> the entries in that part of the day
        candidates = schedule_service.items_overlapping(user_id, d, parse_time(entities["window_start"]),
                                                        parse_time(entities["window_end"]))
    if not candidates:
        items = schedule_service.items_for_date(user_id, d)
        return {"status": "not_found", "date": d.isoformat(), "available": [i.to_dict(False) for i in items]}
    if len(candidates) > 1:
        return {"status": "ambiguous", "date": d.isoformat(), "candidates": [i.to_dict(False) for i in candidates]}
    item = candidates[0]

    wants_cancel = bool(re.search(r"\b(cancel|remove|delete|drop)\b", message.lower())) and not any(
        entities.get(k) for k in ("new_start_time", "new_end_time", "new_date", "new_activity"))
    if wants_cancel:
        payload = {"operation": "cancel", "item_id": item.id, "reason": entities.get("reason")}
        summary = f"Cancel '{item.activity}' ({fmt_time_12h(item.start_time)}-{fmt_time_12h(item.end_time)}) on {item.schedule_date:%d %b}"
        warnings: list[str] = []
    else:
        changes = {}
        if entities.get("new_start_time"):
            changes["start_time"] = entities["new_start_time"]
        if entities.get("new_end_time"):
            changes["end_time"] = entities["new_end_time"]
        if entities.get("new_date"):
            changes["date"] = entities["new_date"]
        if entities.get("new_activity"):
            changes["activity"] = entities["new_activity"]
        if not changes:
            return {"status": "no_changes", "item": item.to_dict(False)}
        normalized = schedule_service.normalize_changes(item, changes)  # raises ValidationError if invalid
        new = {
            "date": normalized.get("schedule_date", item.schedule_date).isoformat(),
            "start_time": normalized.get("start_time", item.start_time).strftime("%H:%M"),
            "end_time": normalized.get("end_time", item.end_time).strftime("%H:%M"),
            "activity": normalized.get("activity", item.activity),
        }
        payload = {"operation": "update", "item_id": item.id, "changes": new, "reason": entities.get("reason"),
                   "expected_version": item.version}
        summary = (f"Change '{item.activity}' on {item.schedule_date:%d %b} from "
                   f"{fmt_time_12h(item.start_time)}-{fmt_time_12h(item.end_time)} to "
                   f"{fmt_time_12h(parse_time(new['start_time']))}-{fmt_time_12h(parse_time(new['end_time']))}")
        if new["date"] != item.schedule_date.isoformat():
            summary += f" on {parse_date(new['date']):%d %b}"
        if new["activity"] != item.activity:
            summary += f", renamed to '{new['activity']}'"
        warnings = _overlaps_for(user_id, item, new)

    # supersede older pending actions
    for old in db.session.scalars(select(PendingAction).where(PendingAction.user_id == user_id,
                                                              PendingAction.status == "pending")):
        old.status, old.resolved_at = "cancelled", utcnow_naive()
    action = PendingAction(user_id=user_id, session_id=session_id, action_type="schedule_change", payload=payload,
                           summary=summary[:500], expires_at=utcnow_naive() + timedelta(minutes=PENDING_TTL_MINUTES))
    db.session.add(action)
    db.session.commit()
    return {"status": "pending_confirmation", "action": action.to_dict(), "warnings": warnings}


def _overlaps_for(user_id: int, item: ScheduleItem, new: dict) -> list[str]:
    d, st, et = parse_date(new["date"]), parse_time(new["start_time"]), parse_time(new["end_time"])
    return [f"Overlaps '{o.activity}' ({o.start_time:%H:%M}-{o.end_time:%H:%M})"
            for o in schedule_service.items_for_date(user_id, d)
            if o.id != item.id and o.start_time < et and o.end_time > st]


def get_pending(user_id: int, session_id: int | None = None) -> PendingAction | None:
    """The user's open confirmation. With session_id, only one proposed in that chat session, so a
    "yes" typed in another conversation never applies a change the user cannot see there."""
    q = select(PendingAction).where(PendingAction.user_id == user_id, PendingAction.status == "pending")
    if session_id is not None:
        q = q.where(PendingAction.session_id == session_id)
    action = db.session.scalar(q.order_by(PendingAction.id.desc()))
    if action and action.expires_at < utcnow_naive():
        action.status, action.resolved_at = "expired", utcnow_naive()
        db.session.commit()
        return None
    return action


def _get_action(user_id: int, action_id: int) -> PendingAction:
    action = db.session.get(PendingAction, action_id)
    if not action or action.user_id != user_id:
        raise NotFoundError(f"Pending action {action_id} not found.")
    if action.status == "pending" and action.expires_at < utcnow_naive():
        action.status, action.resolved_at = "expired", utcnow_naive()
        db.session.commit()
    if action.status != "pending":
        raise ConflictError(f"Action is already {action.status}.")
    return action


def confirm_action(user_id: int, action_id: int) -> dict:
    action = _get_action(user_id, action_id)
    p = action.payload
    if p["operation"] == "forget_memory":
        from . import memory_service
        mem = memory_service.update_memory(user_id, p["memory_id"], {"is_active": False})  # reversible (hidden)
        action.status, action.resolved_at = "confirmed", utcnow_naive()
        db.session.commit()
        return {"action": action.to_dict(), "memory": mem.to_dict(), "warnings": []}
    if p["operation"] == "create":
        try:
            item, warnings = schedule_service.create_item(user_id, {**p["entry"], "reason": "Added via chatbot"},
                                                          source="chat")
        except AppError:
            action.status, action.resolved_at = "cancelled", utcnow_naive()
            db.session.commit()
            raise
        action.status, action.resolved_at = "confirmed", utcnow_naive()
        db.session.commit()
        return {"action": action.to_dict(), "item": item.to_dict(), "warnings": warnings}
    item = schedule_service.get_item(user_id, p["item_id"])
    if p["operation"] == "update" and item.version != p.get("expected_version"):
        action.status, action.resolved_at = "cancelled", utcnow_naive()
        db.session.commit()
        raise ConflictError("The schedule entry changed since this was proposed. Please ask again.")
    reason = p.get("reason") or "Changed via chatbot"
    if p["operation"] == "cancel":
        item = schedule_service.delete_item(user_id, item.id, reason, source="chat")
        warnings = []
    else:
        item, warnings = schedule_service.update_item(user_id, item.id, p["changes"], reason, source="chat")
    action.status, action.resolved_at = "confirmed", utcnow_naive()
    db.session.commit()
    return {"action": action.to_dict(), "item": item.to_dict(), "warnings": warnings}


def cancel_action(user_id: int, action_id: int) -> dict:
    action = _get_action(user_id, action_id)
    action.status, action.resolved_at = "cancelled", utcnow_naive()
    db.session.commit()
    return action.to_dict()


@register_intent("SCHEDULE_UPDATE")
def _schedule_update(user_id, session_id, message, cls, language):
    ent = cls.get("entities", {})
    try:
        res = propose_change(user_id, session_id, ent, message)
    except ValidationError as exc:
        msg = f"I can't make that change: {exc.message}"
        return HandlerResult(facts=f"The requested change is INVALID and was NOT applied: {exc.message}",
                             fallback_reply=msg, data={"status": "invalid", "error": exc.message})
    st = res["status"]
    if st == "not_found":
        avail = "\n".join(f"- {i['start_time']}-{i['end_time']} {i['activity']}" for i in res["available"]) or "(none)"
        msg = f"I couldn't find a matching schedule entry on {res['date']}. Entries that day:\n{avail}"
        return HandlerResult(facts=msg + "\nAsk the user which entry they mean. Nothing was changed.",
                             fallback_reply=msg, data=res)
    if st == "ambiguous":
        opts = "\n".join(f"- {c['start_time']}-{c['end_time']} {c['activity']}" for c in res["candidates"])
        msg = f"More than one entry matches. Which one do you mean?\n{opts}"
        return HandlerResult(facts=msg + "\nNothing was changed.", fallback_reply=msg, data=res)
    if st == "no_changes":
        msg = f"What would you like to change about '{res['item']['activity']}'? (e.g. new time)"
        return HandlerResult(facts=msg, fallback_reply=msg, data=res)
    summary = res["action"]["summary"]
    warn = (" Note: " + "; ".join(res["warnings"]) + ".") if res["warnings"] else ""
    msg = f"{summary}.{warn} Shall I apply this change? (yes / no)"
    return HandlerResult(
        facts=f"PROPOSED (not yet applied) change: {summary}.{warn} The original schedule will be preserved.",
        fallback_reply=msg, data=res,
        extra_instructions="Restate the proposed change clearly, mention any overlap, and ask the user to "
                           "confirm with yes or no. Do NOT say it has been changed.")


# ---------------------------------------------------------------- add / complete / free time (work offline)

@register_intent("SCHEDULE_ADD")
def _schedule_add(user_id, session_id, message, cls, language):
    """Propose a new entry; it is only saved after the user confirms (same flow as changes)."""
    ent = cls.get("entities", {})
    problem = _date_problem(cls)
    if problem:
        return problem
    activity = (ent.get("activity") or ent.get("new_activity") or "").strip()
    start = ent.get("new_start_time") or ent.get("time")
    if not activity or not start:
        missing = " and ".join(x for x, ok in (("what the activity is", activity), ("a start time", start)) if not ok)
        msg = f"I can add that, but I need {missing}. For example: \"add Gym tomorrow at 6 PM\" or \"add Team call 4-5 PM\"."
        return HandlerResult(facts=msg + " Nothing was saved.", fallback_reply=msg, data={"status": "needs_details"})
    d = _entity_date(cls) or today_local()
    st = parse_time(start)
    assumed_end = not ent.get("new_end_time")
    if assumed_end:
        end_dt = datetime.combine(d, st) + timedelta(hours=1)
        if end_dt.date() != d:
            msg = "That start time is too late to add a one-hour activity on the same day. Please give an end time."
            return HandlerResult(facts=msg, fallback_reply=msg, data={"status": "invalid"})
        et = end_dt.time()
    else:
        et = parse_time(ent["new_end_time"])
    entry = {"date": d.isoformat(), "start_time": st.strftime("%H:%M"), "end_time": et.strftime("%H:%M"),
             "activity": activity[:255]}
    from . import document_service
    clean, reason = document_service.validate_entry(entry)
    if reason:
        msg = f"I can't add that: {reason}."
        return HandlerResult(facts=msg + " Nothing was saved.", fallback_reply=msg, data={"status": "invalid", "error": reason})
    overlaps = [f"Overlaps '{o.activity}' ({o.start_time:%H:%M}-{o.end_time:%H:%M})"
                for o in schedule_service.items_for_date(user_id, d) if o.start_time < et and o.end_time > st]
    for old in db.session.scalars(select(PendingAction).where(PendingAction.user_id == user_id,
                                                              PendingAction.status == "pending")):
        old.status, old.resolved_at = "cancelled", utcnow_naive()
    summary = f"Add '{clean['activity']}' on {long_label(d)}, {fmt_time_12h(st)} – {fmt_time_12h(et)}"
    action = PendingAction(user_id=user_id, session_id=session_id, action_type="schedule_change",
                           payload={"operation": "create", "entry": clean}, summary=summary[:500],
                           expires_at=utcnow_naive() + timedelta(minutes=PENDING_TTL_MINUTES))
    db.session.add(action)
    db.session.commit()
    note = " (No end time given, so I used 1 hour.)" if assumed_end else ""
    warn = (" Note: " + "; ".join(overlaps) + ".") if overlaps else ""
    msg = f"{summary}.{note}{warn} Shall I add it? (yes / no)"
    return HandlerResult(facts=f"PROPOSED (not yet saved): {summary}.{note}{warn}", fallback_reply=msg,
                         data={"status": "pending_confirmation", "action": action.to_dict(), "warnings": overlaps},
                         extra_instructions="Restate the new entry and ask the user to confirm with yes or no. "
                                            "Do NOT say it has been added.")


@register_intent("ACTIVITY_COMPLETE")
def _activity_complete(user_id, session_id, message, cls, language):
    """Mark a scheduled item as completed. If no scheduled item matches, record it as a check-in instead."""
    ent = cls.get("entities", {})
    d = _entity_date(cls) or today_local()
    hint = ent.get("activity") or re.sub(
        r"(?i)\b(i|i've|i have|have|has|completed|finished|done|with|mark|marked|as|is|are|the|my|today|"
        r"mudichiten|mudichitten|mudinjathu)\b", " ", message)
    hint = re.sub(r"\s+", " ", hint).strip(" .!,")
    candidates = [i for i in find_target_items(user_id, d, hint, None) if i.status != "completed"] if hint else []
    if len(candidates) > 1 and len({c.activity.lower() for c in candidates}) == 1:
        # Same activity several times that day: take the one running now / most recently started.
        now = now_local()
        started = [c for c in candidates if d < now.date() or c.start_time <= now.time()]
        candidates = [started[-1] if started else candidates[0]]
    if len(candidates) > 1:
        opts = "\n".join(f"- {_t(c.start_time)} – {_t(c.end_time)} {c.activity}" for c in candidates)
        msg = f"Several scheduled activities match. Which one did you complete?\n{opts}"
        return HandlerResult(facts=msg + " Nothing was changed.", fallback_reply=msg,
                             data={"status": "ambiguous", "candidates": [c.to_dict(False) for c in candidates]})
    if not candidates:
        from .chat_integrations import _checkin  # not a scheduled item: record what they did
        return _checkin(user_id, session_id, message, {"entities": {"checkin_text": message}}, language)
    item, _w = schedule_service.update_item(user_id, candidates[0].id, {"status": "completed"},
                                            "Marked completed via chatbot", source="chat")
    msg = (f"Nice work! Marked '{item.activity}' ({_t(item.start_time)} – {_t(item.end_time)}) on "
           f"{long_label(item.schedule_date)} as completed.")
    return HandlerResult(facts="SAVED: " + msg, fallback_reply=msg,
                         data={"status": "completed", "item": item.to_dict()},
                         extra_instructions="Congratulate the user briefly on completing it.")


def free_slots(user_id: int, d: date, win_start: time, win_end: time) -> tuple[list[tuple[time, time]], list]:
    """Gaps between active items inside [win_start, win_end). Busy intervals are merged (no double counting)."""
    items = schedule_service.items_overlapping(user_id, d, win_start, win_end)
    gaps, cursor = [], win_start
    for i in items:
        s, e = max(i.start_time, win_start), min(i.end_time, win_end)
        if s > cursor:
            gaps.append((cursor, s))
        cursor = max(cursor, e)
    if cursor < win_end:
        gaps.append((cursor, win_end))
    return gaps, items


@register_intent("FREE_TIME")
def _free_time(user_id, session_id, message, cls, language):
    problem = _date_problem(cls)
    if problem:
        return problem
    from flask import current_app
    d = _entity_date(cls) or today_local()
    ent = cls.get("entities", {})
    # "Can I schedule gym at 6 PM?" -> check that one slot (default 1 hour) for conflicts
    if ent.get("time") and re.search(r"(?i)\bcan i\b|\bis .* free\b|\bfree at\b", message):
        st = parse_time(ent["time"])
        end_dt = datetime.combine(d, st) + timedelta(hours=1)
        et = end_dt.time() if end_dt.date() == d else time(23, 59)
        clashes = schedule_service.items_overlapping(user_id, d, st, et)
        slot = f"{fmt_time_12h(st)} – {fmt_time_12h(et)} on {_day_label(d)}"
        if clashes:
            names = "; ".join(f"{c.activity} ({fmt_time_12h(c.start_time)} – {fmt_time_12h(c.end_time)})" for c in clashes)
            gaps, _ = free_slots(user_id, d, time(current_app.config["TRACKING_START_HOUR"]),
                                 time(current_app.config["TRACKING_END_HOUR"]))
            alt = next(((a, b) for a, b in gaps if (datetime.combine(d, b) - datetime.combine(d, a)).seconds >= 3600
                        and (d != now_local().date() or a >= now_local().time())), None)
            msg = f"No — {slot} conflicts with {names}."
            if alt:
                msg += f" The next free hour is {fmt_time_12h(alt[0])} – {fmt_time_12h(alt[1])}."
        else:
            msg = f"Yes — {slot} is free. Say \"add <activity> at {fmt_time_12h(st)}\" if you'd like me to add it."
        return HandlerResult(facts=msg, fallback_reply=msg,
                             data={"date": d.isoformat(), "slot": {"start": st.strftime("%H:%M"), "end": et.strftime("%H:%M")},
                                   "conflicts": [c.to_dict(False) for c in clashes], "free": not clashes})
    window = _window(cls)
    if window and window["end"] > window["start"]:
        ws, we, wlabel = window["start"], window["end"], window["label"]
    else:  # whole tracking day (night windows wrap midnight; use the tracking day instead)
        ws, we = time(current_app.config["TRACKING_START_HOUR"]), time(current_app.config["TRACKING_END_HOUR"])
        wlabel = f"{fmt_time_12h(ws)} – {fmt_time_12h(we)}"
    now = now_local()
    if d == now.date() and now.time() > ws:
        ws = min(we, now.time().replace(second=0, microsecond=0))
        wlabel += " (from now)"
    if ws >= we:
        msg = f"That time period has already passed for {_day_label(d)}."
        return HandlerResult(facts=msg, fallback_reply=msg, data={"free_slots": []})
    gaps, items = free_slots(user_id, d, ws, we)
    mins = sum((datetime.combine(d, b) - datetime.combine(d, a)).seconds // 60 for a, b in gaps)
    head = f"Free time on {_day_label(d)} – {wlabel}:"
    if not gaps:
        msg = f"{head}\nNo free slots — that period is fully scheduled."
    else:
        lines = [f"{_t(a)} – {_t(b)} ({(datetime.combine(d, b) - datetime.combine(d, a)).seconds // 60} min)" for a, b in gaps]
        msg = f"{head}\n" + "\n".join(lines) + f"\n\nTotal free: {mins // 60}h {mins % 60}m"
        if not items:
            msg += " (nothing is scheduled in this period)"
    return HandlerResult(facts=msg, fallback_reply=msg,
                         data={"date": d.isoformat(), "free_slots": [{"start": a.strftime("%H:%M"), "end": b.strftime("%H:%M")}
                                                                     for a, b in gaps], "free_minutes": mins})


def _is_new_session(session_id) -> bool:
    """True when the message being handled is the first one in its chat session."""
    from ..models import ChatMessage

    if not session_id:
        return True
    return db.session.scalar(select(func.count(ChatMessage.id)).where(ChatMessage.session_id == session_id)) <= 1


def _confirmation_hook(user_id, session_id, message, language):
    is_yes, is_no = bool(_YES.match(message)), bool(_NO.match(message))
    if not (is_yes or is_no):
        return None
    action = get_pending(user_id, session_id)
    if not action and _is_new_session(session_id):
        # A "yes" that starts a new conversation (API clients that send no session_id) answers the
        # user's latest open question, as before. A "yes" typed in a different, ongoing conversation
        # never applies a change proposed elsewhere.
        action = get_pending(user_id)
    if not action:
        return None
    try:
        if is_yes:
            res = confirm_action(user_id, action.id)
            if action.payload["operation"] == "forget_memory":
                msg = (f"Done — I've forgotten \"{res['memory']['content']}\". (It's hidden, not erased: you can "
                       "restore it on the Personal Memory page.)")
                return HandlerResult(facts="APPLIED: " + msg, fallback_reply=msg, data={"confirmed": res})
            item = res["item"]
            warn = (" Note: " + "; ".join(res["warnings"]) + ".") if res["warnings"] else ""
            if action.payload["operation"] == "cancel":
                msg = f"Done. '{item['activity']}' is cancelled. The original entry is kept in history."
            elif action.payload["operation"] == "create":
                msg = f"Added! '{item['activity']}' is scheduled {item['start_time']}-{item['end_time']} on {item['date']}.{warn}"
            else:
                msg = (f"Done! '{item['activity']}' is now {item['start_time']}-{item['end_time']} on {item['date']}."
                       f"{warn} I'll use the revised schedule from now on.")
            return HandlerResult(facts="APPLIED: " + msg, fallback_reply=msg, data={"confirmed": res})
        res = cancel_action(user_id, action.id)
        msg = ("Okay, I won't forget it — your memory is kept." if action.payload.get("operation") == "forget_memory"
               else "Okay, I left your schedule unchanged.")
        return HandlerResult(facts="The user declined. " + msg, fallback_reply=msg, data={"cancelled": res})
    except AppError as exc:
        msg = f"I couldn't apply the change: {exc.message}"
        return HandlerResult(facts=msg, fallback_reply=msg, data={"error": exc.message})


CONFIRMATION_HOOK.append(_confirmation_hook)

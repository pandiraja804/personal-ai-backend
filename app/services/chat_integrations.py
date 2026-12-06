"""Step 11 – wires Module 3 (activity tracker) into the central chatbot and adds a
"today snapshot" context provider so every reply is aware of schedule, goals and check-ins.
(Modules 4, 5 and 6 register their own intents in their service modules.)
"""
import logging
import re
from datetime import time

from ..utils.datetime_utils import fmt_time_12h, now_local, today_local
from ..utils.errors import AppError, ConflictError, ValidationError
from ..utils.validators import parse_date, parse_time
from . import activity_service, schedule_service
from .chat_service import HandlerResult, register_intent

log = logging.getLogger(__name__)


def _today_snapshot(user_id: int, message: str, intent: str = "") -> str:
    now = now_local()
    d = now.date()
    lines = []
    items = schedule_service.items_for_date(user_id, d)
    if items:
        cur = [i for i in items if i.start_time <= now.time() < i.end_time]
        nxt = [i for i in items if i.start_time > now.time()]
        lines.append(f"Today's schedule has {len(items)} entries.")
        if cur:
            lines.append("Scheduled now: " + "; ".join(f"{i.activity} ({fmt_time_12h(i.start_time)}-"
                                                       f"{fmt_time_12h(i.end_time)})" for i in cur))
        if nxt:
            lines.append(f"Next: {nxt[0].activity} at {fmt_time_12h(nxt[0].start_time)}")
    else:
        lines.append("No schedule uploaded for today.")
    goals = activity_service.get_goals(user_id, d)
    if goals:
        lines.append("Today's goals: " + "; ".join(f"{g['goal']} [{g['status']}]" for g in goals))
    pending = activity_service.pending_checkins(user_id, d)
    if pending:
        lines.append("Hourly check-ins awaiting a response: " + ", ".join(
            f"{p['start_time']}-{p['end_time']}" for p in pending))
    return "CONTEXT – today snapshot (from database):\n" + "\n".join(lines)


# Not registered as an automatic context provider any more: schedule answers carry their own verified
# facts, and adding today's schedule to unrelated answers was a context-injection bug.


def _pick_slot(user_id: int, time_hint: str | None) -> time | None:
    """Explicit hour from the message, else the most recent finished slot still waiting, else default."""
    if time_hint:
        try:
            t = parse_time(time_hint)
            return time(t.hour)
        except ValidationError:
            pass
    pending = activity_service.pending_checkins(user_id, today_local())
    if pending:
        return parse_time(pending[-1]["start_time"])
    return None


_HOURS_WORDS = {"one": 1, "an": 1, "a": 1, "two": 2, "three": 3, "four": 4, "1": 1, "2": 2, "3": 3, "4": 4}


def _hours_claimed(message: str) -> int:
    m = re.search(r"(?i)\bfor (an|a|one|two|three|four|\d) hours?\b|\b(two|three|four|\d) hours\b", message)
    if not m:
        return 1
    return min(4, _HOURS_WORDS.get((m.group(1) or m.group(2)).lower(), 1))


@register_intent("ACTIVITY_CHECKIN")
def _checkin(user_id, session_id, message, cls, language):
    ent = cls.get("entities", {})
    text = ent.get("checkin_text") or message
    hours = _hours_claimed(message)
    if hours > 1 and not ent.get("time"):
        return _multi_hour_checkin(user_id, text, hours)
    start = _pick_slot(user_id, ent.get("time"))
    try:
        row = activity_service.submit_checkin(user_id, text, None, start, source="chat")
    except ConflictError as exc:
        msg = (f"You've already checked in for that hour. If you want to correct it, tell me what to change "
               f"(activity id {exc.details.get('activity_id') if exc.details else '?'}).")
        return HandlerResult(facts="Check-in NOT saved: " + exc.message, fallback_reply=msg,
                             data={"error": exc.message, **(exc.details or {})})
    except AppError as exc:
        return HandlerResult(facts="Check-in NOT saved: " + exc.message,
                             fallback_reply=f"I couldn't record that: {exc.message}", data={"error": exc.message})
    label = row.to_dict()["category_label"]
    plan = ""
    if row.matches_plan is True:
        plan = " This matches your plan."
    elif row.matches_plan is False:
        plan = " This differs from what was planned for that hour."
    msg = f"Recorded {row.start_time:%H:%M}-{row.end_time:%H:%M} as {label}.{plan}"
    return HandlerResult(facts=f"SAVED check-in: {msg} AI summary: {row.ai_description or '-'}",
                         fallback_reply=msg, data={"activity": row.to_dict()},
                         extra_instructions="Acknowledge the check-in in one or two warm sentences; if it was a "
                                            "distraction, be kind and suggest refocusing on the next planned task.")


def _multi_hour_checkin(user_id: int, text: str, hours: int) -> HandlerResult:
    """'I worked on the chatbot for two hours' -> check-ins for the last N finished hours (each validated)."""
    now = now_local()
    start_h, end_h = activity_service.tracking_hours()
    last_end = min(now.hour, end_h)
    saved, skipped = [], []
    for h in range(last_end - hours, last_end):
        if h < start_h:
            continue
        try:
            saved.append(activity_service.submit_checkin(user_id, text, None, time(h), source="chat"))
        except AppError as exc:
            skipped.append(f"{h:02d}:00-{h + 1:02d}:00 ({exc.message.split('.')[0]})")
    if not saved:
        msg = "I couldn't record those hours: " + ("; ".join(skipped) or "no finished tracking hours yet today.")
        return HandlerResult(facts="NOT saved. " + msg, fallback_reply=msg, data={"error": msg})
    rows = "; ".join(f"{r.start_time:%H:%M}-{r.end_time:%H:%M} as {r.to_dict()['category_label']}" for r in saved)
    msg = f"Recorded {len(saved)} hour(s): {rows}."
    if skipped:
        msg += " Not recorded: " + "; ".join(skipped) + "."
    return HandlerResult(facts="SAVED " + msg, fallback_reply=msg,
                         data={"activities": [r.to_dict() for r in saved], "activity": saved[-1].to_dict()})


def _fmt_m(m: int) -> str:
    h, mm = divmod(int(m), 60)
    return f"{h}h {mm}m" if h else f"{mm}m"


@register_intent("TRACKER_QUERY")
def _tracker(user_id, session_id, message, cls, language):
    """Questions about what was actually tracked/completed (activity logs + check-in slots), never the plan."""
    from . import productivity_service
    q = message.lower()
    ent = cls.get("entities", {})
    d = parse_date(ent["date"]) if ent.get("date") else today_local()
    label = "today" if d == today_local() else f"on {d:%A, %d %b %Y}"
    logs = activity_service.activities_for_date(user_id, d)
    real = [r for r in logs if r.category != "missed_checkin"]
    data = {"date": d.isoformat()}

    if re.search(r"miss", q):
        missed = [r for r in logs if r.category == "missed_checkin"]
        pending = activity_service.pending_checkins(user_id, d)
        if not missed and not pending:
            msg = f"No missed check-ins {label}."
        else:
            parts = []
            if missed:
                parts.append("Missed: " + ", ".join(f"{r.start_time:%H:%M}-{r.end_time:%H:%M}" for r in missed))
            if pending:
                parts.append("Still open (you can still answer): " + ", ".join(
                    f"{p['start_time']}-{p['end_time']}" for p in pending))
            msg = f"Check-ins {label}:\n" + "\n".join(parts)
        data.update(missed=[r.to_dict() for r in missed], pending=pending)
        return HandlerResult(facts=msg, fallback_reply=msg, data=data)

    if re.search(r"pending|remaining|unfinished", q):
        if "check" in q:
            pending = activity_service.pending_checkins(user_id, d)
            msg = (f"Open check-ins {label}: " + ", ".join(f"{p['start_time']}-{p['end_time']}" for p in pending) + "."
                   if pending else f"No open check-ins {label}.")
            data["pending_checkins"] = pending
        else:
            items = [i for i in schedule_service.items_for_date(user_id, d) if i.status not in ("completed", "skipped")]
            if d == today_local():
                now_t = now_local().time()
                items = [i for i in items if i.end_time > now_t]
            msg = (f"Pending planned activities {label}:\n" + "\n".join(
                f"• {i.start_time:%I:%M %p} – {i.end_time:%I:%M %p}: {i.activity}" for i in items)
                if items else f"No pending planned activities {label}.")
            data["pending_items"] = [i.to_dict(False) for i in items]
        return HandlerResult(facts=msg, fallback_reply=msg, data=data)

    m = productivity_service.compute_daily(user_id, d)
    if re.search(r"how (many|much) (hours|time)|hours (tracked|logged|worked)|tracked (time|hours)|time (tracked|logged)", q):
        if not m["tracked_minutes"]:
            msg = f"No time has been tracked {label} yet."
        else:
            mins = m["minutes"]
            msg = (f"You tracked {_fmt_m(m['tracked_minutes'])} {label}: productive {_fmt_m(mins['productive_work'])}, "
                   f"learning {_fmt_m(mins['learning'])}, breaks {_fmt_m(mins['break'])}, distraction "
                   f"{_fmt_m(mins['distraction'])}, personal {_fmt_m(mins['personal_activity'])}, unclassified "
                   f"{_fmt_m(mins['unclassified'])}.")  # parts always add up to the total
            if m["missed_checkins"]:
                msg += f" {m['missed_checkins']} check-in(s) were missed (not counted)."
        data["tracked_minutes"] = m["tracked_minutes"]
        return HandlerResult(facts="MEASURED: " + msg, fallback_reply=msg, data=data)

    # what did I complete / do / show my completed activities
    done_items = [i for i in schedule_service.items_for_date(user_id, d) if i.status == "completed"]
    lines = []
    if done_items:
        lines.append("Planned activities marked completed:")
        lines += [f"• {i.start_time:%I:%M %p} – {i.end_time:%I:%M %p}: {i.activity}" for i in done_items]
    if real:
        lines.append("Hours you checked in:")
        lines += [f"• {r.start_time:%H:%M}-{r.end_time:%H:%M}: {r.user_response or r.ai_description or '-'} "
                  f"({r.to_dict()['category_label']})" for r in real]
    msg = (f"What you completed {label}:\n" + "\n".join(lines)) if lines else (
        f"Nothing is recorded as completed {label} yet — no planned activity is marked done and there are no "
        "check-ins. (Planned activities only count once you complete or check in on them.)")
    data.update(completed_items=[i.to_dict(False) for i in done_items], checkins=[r.to_dict() for r in real])
    return HandlerResult(facts=msg, fallback_reply=msg, data=data)


def _split_goals(message: str) -> list[str]:
    body = re.sub(r"^.*?\b(goals?|priorit\w+)\b[^:]*:?", "", message, count=1, flags=re.I).strip()
    parts = re.split(r"\n|;|\d+[.)]\s+|,\s*(?:and\s+)?|\s+and\s+", body)
    return [p.strip(" -•.") for p in parts if len(p.strip(" -•.")) >= 3][:10]


_GOAL_QUESTION = re.compile(r"(?i)^(what|which|show|list|did|do|have|how|are|is|any)\b|\?\s*$|\bpending goals?\b")
_GOAL_COMPLETE = re.compile(r"(?i)\bmark\b.*\b(done|complete|completed|achieved|finished)\b|\b(completed|achieved|finished) "
                            r"(my|the)\b.*\bgoal\b|\bgoal\b.*\b(is )?(done|completed|achieved)\b")
_GOAL_ADD = re.compile(r"(?i)\b(add|set|new|create)\b (a |another |new )?goals?\b|\bmy goals? (for )?today (is|are)\b"
                       r"|\bgoals?\s*:")


@register_intent("DAILY_GOALS")
def _goals(user_id, session_id, message, cls, language):
    """Read, add or complete today's goals. Questions never create goals."""
    d = parse_date(cls["entities"]["date"]) if cls.get("entities", {}).get("date") else today_local()
    label = "today" if d == today_local() else f"on {d:%A, %d %b %Y}"
    existing = activity_service.get_goals(user_id, d)

    if _GOAL_COMPLETE.search(message) and not _GOAL_QUESTION.search(message):
        words = {w for w in re.findall(r"[a-z]{3,}", message.lower())} - {
            "mark", "goal", "goals", "done", "completed", "complete", "achieved", "finished", "the", "my", "as", "today"}
        open_goals = [g for g in existing if g["status"] != "achieved"]
        def _stems(ws):  # "learning" goal matches "Learn Python decorators"
            return {w[:5] for w in ws}
        matches = [g for g in open_goals if _stems(words) & _stems(re.findall(r"[a-z]{3,}", g["goal"].lower()))]
        if len(matches) != 1:
            options = matches or open_goals
            msg = ("Which goal did you complete?\n" + "\n".join(f"• {g['goal']}" for g in options)
                   if options else f"You have no open goals {label}.")
            return HandlerResult(facts=msg + " Nothing was changed.", fallback_reply=msg, data={"goals": existing})
        updated = activity_service.update_goal(user_id, matches[0]["id"], {"status": "achieved"})
        msg = f"Great job! Marked \"{updated.goal_text}\" as achieved."
        return HandlerResult(facts="SAVED: " + msg, fallback_reply=msg,
                             data={"goal": updated.to_dict(), "goals": activity_service.get_goals(user_id, d)})

    goals = cls.get("entities", {}).get("goals") or []
    if not goals and _GOAL_ADD.search(message) and not _GOAL_QUESTION.search(message):
        goals = _split_goals(message)
    if goals:
        try:
            created = activity_service.create_goals(user_id, goals, d, source="chat")
        except ValidationError as exc:
            return HandlerResult(facts="Goals NOT saved: " + exc.message, fallback_reply=exc.message)
        all_goals = activity_service.get_goals(user_id, d)
        listing = "\n".join(f"- {g['goal']}" for g in all_goals)
        return HandlerResult(facts=f"SAVED {len(created)} new goal(s). Goals {label}:\n{listing}",
                             fallback_reply=f"Saved your goals for {label}:\n{listing}",
                             data={"goals": all_goals, "created": [g.to_dict() for g in created]},
                             extra_instructions="Confirm the goals and add one short encouraging line.")

    # questions: what are my goals / pending goals / did I complete my goals
    if not existing:
        msg = f"You haven't set any goals {label}. Tell me, for example: \"add a goal: finish the API module\"."
        return HandlerResult(facts=msg, fallback_reply=msg, data={"goals": []})
    q = message.lower()
    shown = [g for g in existing if g["status"] != "achieved"] if "pending" in q else existing
    done = sum(1 for g in existing if g["status"] == "achieved")
    lines = [f"• {g['goal']} — {g['status'].replace('_', ' ')}" for g in shown]
    head = (f"Pending goals {label}:" if "pending" in q else f"Your goals {label} ({done} of {len(existing)} achieved):")
    msg = head + "\n" + ("\n".join(lines) if lines else "None — all achieved!")
    return HandlerResult(facts=msg, fallback_reply=msg, data={"goals": existing})

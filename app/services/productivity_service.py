"""Module 5 – AI Productivity Analyzer.

Measured metrics are computed deterministically from activity_logs and schedule_items.
AI output (feedback/recommendations) is stored and returned separately from measured data.

Rules:
- Missing data is never treated as wasted time (missed check-ins are reported separately).
- Overlapping intervals are merged (no double counting).
- Breaks are their own category, never distraction.
- Adherence = completed / (completed + incomplete); items with no data are excluded.
"""
import logging
import re
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta

from sqlalchemy import select

from ..extensions import db
from ..models import ActivityLog, DailyGoal, DailySummary, ProductivityScore
from ..utils.datetime_utils import month_bounds, now_local, today_local, utcnow_naive, week_bounds
from ..utils.errors import AIServiceError, NotFoundError, ValidationError
from . import activity_service, ai_service, schedule_service
from .chat_service import HandlerResult, register_intent

log = logging.getLogger(__name__)

CATS = ("productive_work", "learning", "distraction", "break", "personal_activity", "unclassified")
MAX_PERIOD_DAYS = 92


def _m(t: time) -> int:
    return t.hour * 60 + t.minute


def _merge_minutes(logs: list[ActivityLog]) -> tuple[dict, int, int, int]:
    """Interval union per category; earlier-starting record wins overlapping minutes.
    Returns (minutes_by_category, tracked_minutes, missed_minutes, missed_count)."""
    by_cat = {c: 0 for c in CATS}
    missed_minutes = missed_count = 0
    covered_until = -1
    for lg in sorted(logs, key=lambda x: (_m(x.start_time), x.id)):
        s, e = _m(lg.start_time), _m(lg.end_time)
        s = max(s, covered_until)
        if e <= s:
            continue
        mins = e - s
        covered_until = e
        if lg.category == "missed_checkin":
            missed_minutes += mins
            missed_count += 1
        else:
            by_cat[lg.category] += mins
    tracked = sum(by_cat.values())
    return by_cat, tracked, missed_minutes, missed_count


def _text_match(a: str | None, b: str | None) -> bool:
    wa = set(re.findall(r"\w{4,}", (a or "").lower()))
    wb = set(re.findall(r"\w{4,}", (b or "").lower()))
    return bool(wa & wb)


def plan_vs_actual_for_day(user_id: int, d: date, logs: list[ActivityLog] | None = None) -> list[dict]:
    logs = logs if logs is not None else activity_service.activities_for_date(user_id, d)
    items = schedule_service.items_for_date(user_id, d)
    now = now_local()
    out = []
    for it in items:
        s, e = _m(it.start_time), _m(it.end_time)
        overlapping = [lg for lg in logs if _m(lg.start_time) < e and _m(lg.end_time) > s]
        real = [lg for lg in overlapping if lg.category != "missed_checkin"]
        matched_min = 0
        for lg in real:
            if lg.schedule_item_id == it.id and lg.matches_plan is not None:
                is_match = lg.matches_plan  # AI/keyword judgement made against this exact item
            else:
                is_match = _text_match(lg.user_response, it.activity)
            if is_match:
                matched_min += min(e, _m(lg.end_time)) - max(s, _m(lg.start_time))
        planned_min = e - s
        if it.status == "completed":
            status = "completed"
        elif it.status == "skipped":
            status = "incomplete"
        elif d > now.date() or (d == now.date() and e > _m(now.time())):
            status = "upcoming"
        elif matched_min * 2 >= planned_min:
            status = "completed"
        elif real:
            status = "incomplete"
        else:
            status = "no_data"
        out.append({
            "item_id": it.id, "date": d.isoformat(), "planned": {"start_time": it.start_time.strftime("%H:%M"),
                                                                 "end_time": it.end_time.strftime("%H:%M"),
                                                                 "activity": it.activity, "minutes": planned_min},
            "status": status, "matched_minutes": matched_min,
            "actual": [{"start_time": lg.start_time.strftime("%H:%M"), "end_time": lg.end_time.strftime("%H:%M"),
                        "category": lg.category, "response": lg.user_response} for lg in overlapping],
        })
    return out


def compute_daily(user_id: int, d: date) -> dict:
    logs = activity_service.activities_for_date(user_id, d)
    by_cat, tracked, missed_min, missed_count = _merge_minutes(logs)
    pva = plan_vs_actual_for_day(user_id, d, logs)
    counts = Counter(p["status"] for p in pva)
    done, inc = counts.get("completed", 0), counts.get("incomplete", 0)
    adherence = round(done * 100 / (done + inc), 1) if done + inc else None
    goals = db.session.scalars(select(DailyGoal).where(DailyGoal.user_id == user_id, DailyGoal.goal_date == d)).all()
    focus = round((by_cat["productive_work"] + by_cat["learning"]) * 100 / tracked, 1) if tracked else None
    return {
        "date": d.isoformat(), "minutes": by_cat, "tracked_minutes": tracked, "missed_checkins": missed_count,
        "missed_minutes": missed_min, "focus_ratio_percent": focus,
        "planned": {"total": len(pva), "completed": done, "incomplete": inc, "no_data": counts.get("no_data", 0),
                    "upcoming": counts.get("upcoming", 0)},
        "adherence_percent": adherence, "plan_vs_actual": pva,
        "goals": [{"goal": g.goal_text, "status": g.status, "priority": g.priority} for g in goals],
        "distractions": [{"start_time": lg.start_time.strftime("%H:%M"), "response": lg.user_response,
                          "description": lg.ai_description} for lg in logs if lg.category == "distraction"],
    }


# ---------------------------------------------------------------- recommendations

def _rule_recommendations(m: dict) -> list[str]:
    recs = []
    incomplete = [p["planned"]["activity"] for p in m.get("plan_vs_actual", []) if p["status"] == "incomplete"]
    if incomplete:
        recs.append(f"Prioritise unfinished planned work tomorrow: {', '.join(dict.fromkeys(incomplete))}.")
    if m["minutes"]["distraction"] >= 60:
        recs.append(f"Distractions took {m['minutes']['distraction']} minutes. Try blocking social apps during focus hours.")
    if m["missed_checkins"] >= 3:
        recs.append(f"{m['missed_checkins']} check-ins were missed, so part of the day is unmeasured. "
                    "Responding to hourly prompts will make reports more accurate.")
    if m["tracked_minutes"] and m["minutes"]["break"] == 0 and m["tracked_minutes"] >= 240:
        recs.append("No breaks were recorded. Short planned breaks help sustain focus.")
    if not recs and m["tracked_minutes"]:
        recs.append("Keep the same routine tomorrow: your recorded time matched your priorities well.")
    return recs


def _ai_feedback(measured: dict, period: str) -> tuple[str | None, list[str], str]:
    """Returns (feedback, recommendations, source). Source is 'ai' or 'rules'."""
    ai = ai_service.get_ai()
    compact = {k: v for k, v in measured.items() if k not in ("plan_vs_actual", "daily")}
    if "plan_vs_actual" in measured:
        compact["planned_items"] = [{"activity": p["planned"]["activity"], "status": p["status"]}
                                    for p in measured["plan_vs_actual"]]
    if ai.is_available():
        try:
            data = ai.chat_json(
                f"You are a supportive productivity coach. Given MEASURED {period} data (minutes), write brief "
                "feedback and next-day/next-period recommendations. Use ONLY the numbers provided; do not invent "
                "data or scores. Missed check-ins mean UNKNOWN time, not wasted time. Breaks are healthy, not "
                'distractions. Return {"feedback": "2-4 sentences", "recommendations": ["...", "..."]}',
                [{"role": "user", "content": str(compact)}])
            fb = str(data.get("feedback") or "").strip()[:2000] or None
            recs = [str(r).strip()[:300] for r in data.get("recommendations", []) if str(r).strip()][:6]
            if fb or recs:
                return fb, recs, "ai"
        except AIServiceError as exc:
            log.warning("AI feedback failed, using rules: %s", exc.message)
    return None, _rule_recommendations(measured) if "plan_vs_actual" in measured else [], "rules"


# ---------------------------------------------------------------- daily report

def generate_daily_report(user_id: int, d: date, include_ai: bool = True) -> DailySummary:
    if d > today_local():
        raise ValidationError("Cannot generate a report for a future date.")
    m = compute_daily(user_id, d)
    row = db.session.scalar(select(DailySummary).where(DailySummary.user_id == user_id, DailySummary.summary_date == d))
    if not row:
        row = DailySummary(user_id=user_id, summary_date=d)
        db.session.add(row)
    mins = m["minutes"]
    row.productive_minutes, row.learning_minutes = mins["productive_work"], mins["learning"]
    row.distraction_minutes, row.break_minutes = mins["distraction"], mins["break"]
    row.personal_minutes, row.unclassified_minutes = mins["personal_activity"], mins["unclassified"]
    row.tracked_minutes, row.missed_checkins, row.missed_minutes = m["tracked_minutes"], m["missed_checkins"], m["missed_minutes"]
    p = m["planned"]
    row.planned_items_total, row.planned_items_completed = p["total"], p["completed"]
    row.planned_items_incomplete, row.planned_items_unknown = p["incomplete"], p["no_data"]
    row.adherence_percent, row.plan_vs_actual, row.goals_snapshot = m["adherence_percent"], m["plan_vs_actual"], m["goals"]
    if include_ai:
        fb, recs, source = _ai_feedback(m, "daily")
        row.ai_feedback = fb
        row.ai_recommendations = [{"text": r, "source": source} for r in recs]
    row.generated_at = utcnow_naive()
    _upsert_score(user_id, "daily", d, d, m["focus_ratio_percent"], m["adherence_percent"],
                  1 if m["tracked_minutes"] or m["missed_checkins"] else 0,
                  {"minutes": mins, "tracked_minutes": m["tracked_minutes"], "missed_checkins": m["missed_checkins"]},
                  row.ai_feedback)
    db.session.commit()
    return row


def get_daily_report(user_id: int, d: date) -> DailySummary:
    row = db.session.scalar(select(DailySummary).where(DailySummary.user_id == user_id, DailySummary.summary_date == d))
    if not row:
        raise NotFoundError(f"No report generated for {d}. POST to /api/v1/productivity/reports/daily to create one.")
    return row


def list_daily_reports(user_id: int, start: date, end: date) -> list[dict]:
    rows = db.session.scalars(select(DailySummary).where(DailySummary.user_id == user_id,
                                                         DailySummary.summary_date.between(start, end))
                              .order_by(DailySummary.summary_date.desc())).all()
    return [r.to_dict() for r in rows]


def _upsert_score(user_id, period_type, start, end, focus, adherence, days, metrics, ai_summary):
    row = db.session.scalar(select(ProductivityScore).where(
        ProductivityScore.user_id == user_id, ProductivityScore.period_type == period_type,
        ProductivityScore.period_start == start))
    if not row:
        row = ProductivityScore(user_id=user_id, period_type=period_type, period_start=start, period_end=end)
        db.session.add(row)
    row.period_end, row.focus_ratio, row.adherence_percent = end, focus, adherence
    row.days_with_data, row.metrics, row.ai_summary = days, metrics, ai_summary
    return row


# ---------------------------------------------------------------- period analysis

def analyze_period(user_id: int, start: date, end: date, period_type: str, include_ai: bool = False) -> dict:
    if end < start:
        raise ValidationError("end_date must be on or after start_date.")
    if (end - start).days > MAX_PERIOD_DAYS:
        raise ValidationError(f"Period cannot exceed {MAX_PERIOD_DAYS} days.")
    last = min(end, today_local())
    totals = {c: 0 for c in CATS}
    tracked = missed = missed_min = done = inc = no_data = planned_total = 0
    daily, incomplete_counter, distraction_hours = [], Counter(), Counter()
    d = start
    while d <= last:
        m = compute_daily(user_id, d)
        has_data = bool(m["tracked_minutes"] or m["missed_checkins"] or m["planned"]["total"])
        if has_data:
            for c in CATS:
                totals[c] += m["minutes"][c]
            tracked += m["tracked_minutes"]
            missed += m["missed_checkins"]
            missed_min += m["missed_minutes"]
            p = m["planned"]
            done, inc, no_data, planned_total = done + p["completed"], inc + p["incomplete"], no_data + p["no_data"], planned_total + p["total"]
            for pv in m["plan_vs_actual"]:
                if pv["status"] == "incomplete":
                    incomplete_counter[pv["planned"]["activity"]] += 1
            for dist in m["distractions"]:
                distraction_hours[dist["start_time"][:2] + ":00"] += 1
            daily.append({"date": d.isoformat(), "minutes": m["minutes"], "tracked_minutes": m["tracked_minutes"],
                          "missed_checkins": m["missed_checkins"], "focus_ratio_percent": m["focus_ratio_percent"],
                          "adherence_percent": m["adherence_percent"]})
        d += timedelta(days=1)
    days_with_data = sum(1 for x in daily if x["tracked_minutes"])
    focus = round((totals["productive_work"] + totals["learning"]) * 100 / tracked, 1) if tracked else None
    adherence = round(done * 100 / (done + inc), 1) if done + inc else None
    measured = {
        "period_type": period_type, "start_date": start.isoformat(), "end_date": end.isoformat(),
        "days_with_tracked_data": days_with_data, "minutes": totals, "tracked_minutes": tracked,
        "missed_checkins": missed, "missed_minutes_not_counted": missed_min, "focus_ratio_percent": focus,
        "planned_tasks": {"total": planned_total, "completed": done, "incomplete": inc, "no_data": no_data},
        "adherence_percent": adherence,
        "average_per_tracked_day": ({c: round(v / days_with_data) for c, v in totals.items()} if days_with_data else None),
        "most_often_incomplete": [{"activity": a, "times": n} for a, n in incomplete_counter.most_common(5)],
        "distraction_by_hour": dict(sorted(distraction_hours.items())),
        "daily": daily,
    }
    ai = {"summary": None, "recommendations": []}
    if include_ai:
        fb, recs, source = _ai_feedback(measured, period_type)
        ai = {"summary": fb, "recommendations": [{"text": r, "source": source} for r in recs]}
    _upsert_score(user_id, period_type, start, end, focus, adherence, days_with_data,
                  {k: measured[k] for k in ("minutes", "tracked_minutes", "missed_checkins", "planned_tasks")},
                  ai["summary"])
    db.session.commit()
    return {"measured": measured, "ai_generated": ai}


def weekly(user_id: int, d: date, include_ai=False) -> dict:
    s, e = week_bounds(d)
    return analyze_period(user_id, s, e, "weekly", include_ai)


def monthly(user_id: int, d: date, include_ai=False) -> dict:
    s, e = month_bounds(d)
    return analyze_period(user_id, s, e, "monthly", include_ai)


def plan_vs_actual(user_id: int, start: date, end: date) -> list[dict]:
    if end < start or (end - start).days > 31:
        raise ValidationError("Provide a valid range of at most 31 days.")
    out, d = [], start
    while d <= end:
        out.extend(plan_vs_actual_for_day(user_id, d))
        d += timedelta(days=1)
    return out


def trends(user_id: int, days: int = 30) -> dict:
    end = today_local()
    start = end - timedelta(days=days - 1)
    series, d = [], start
    while d <= end:
        m = compute_daily(user_id, d)
        if m["tracked_minutes"] or m["missed_checkins"]:
            series.append({"date": d.isoformat(), "focus_ratio_percent": m["focus_ratio_percent"],
                           "adherence_percent": m["adherence_percent"],
                           "productive_minutes": m["minutes"]["productive_work"],
                           "learning_minutes": m["minutes"]["learning"],
                           "distraction_minutes": m["minutes"]["distraction"],
                           "tracked_minutes": m["tracked_minutes"], "missed_checkins": m["missed_checkins"]})
        d += timedelta(days=1)

    def direction(key):
        vals = [x[key] for x in series if x[key] is not None]
        if len(vals) < 4:
            return {"direction": "insufficient_data", "first_half_avg": None, "second_half_avg": None}
        h = len(vals) // 2
        a, b = sum(vals[:h]) / h, sum(vals[h:]) / (len(vals) - h)
        delta = b - a
        dirn = "stable" if abs(delta) < max(1.0, abs(a) * 0.05) else ("up" if delta > 0 else "down")
        return {"direction": dirn, "first_half_avg": round(a, 1), "second_half_avg": round(b, 1)}

    return {"start_date": start.isoformat(), "end_date": end.isoformat(), "days_with_data": len(series),
            "series": series,
            "trend": {k: direction(k) for k in ("focus_ratio_percent", "adherence_percent", "distraction_minutes",
                                                "productive_minutes", "learning_minutes")}}


def time_wastage(user_id: int, start: date, end: date) -> dict:
    rows, _ = activity_service.activities_in_range(user_id, start, end, "distraction", limit=1000)
    by_hour = Counter(r.start_time.strftime("%H:00") for r in rows)
    by_weekday = Counter(r.activity_date.strftime("%A") for r in rows)
    return {"start_date": start.isoformat(), "end_date": end.isoformat(),
            "distraction_minutes": sum(_m(r.end_time) - _m(r.start_time) for r in rows),
            "occurrences": len(rows), "by_hour": dict(sorted(by_hour.items())), "by_weekday": dict(by_weekday),
            "entries": [r.to_dict() for r in rows[:100]],
            "note": "Only check-ins classified as Distraction are counted. Missed check-ins and breaks are excluded."}


# ---------------------------------------------------------------- chat integration

def _fmt_h(mins: int) -> str:
    h, m = divmod(mins, 60)
    return f"{h}h {m}m" if h else f"{m}m"


def _pct(v) -> str:
    return "n/a" if v is None else f"{v}%"


def _special_report(user_id: int, message: str) -> HandlerResult | None:
    """Focus score / week comparison / trends / time wastage — all from existing measured calculations."""
    q = message.lower()
    today = today_local()
    if re.search(r"compare (this|last) week|this week (vs|versus|compared)|last week", q):
        this_w = weekly(user_id, today)["measured"]
        last_w = weekly(user_id, today - timedelta(days=7))["measured"]
        if not this_w["tracked_minutes"] and not last_w["tracked_minutes"]:
            msg = "There's no tracked activity in this week or last week, so there's nothing to compare yet."
            return HandlerResult(facts=msg, fallback_reply=msg, data={"this_week": this_w, "last_week": last_w})
        def row(label, w):
            m = w["minutes"]
            return (f"{label} ({w['start_date']} – {w['end_date']}): tracked {_fmt_h(w['tracked_minutes'])}, productive "
                    f"{_fmt_h(m['productive_work'])}, learning {_fmt_h(m['learning'])}, distraction "
                    f"{_fmt_h(m['distraction'])}, focus ratio {_pct(w['focus_ratio_percent'])}")
        msg = "MEASURED comparison:\n" + row("This week", this_w) + "\n" + row("Last week", last_w)
        return HandlerResult(facts=msg, fallback_reply=msg.replace("MEASURED comparison", "Week comparison"),
                             data={"this_week": this_w, "last_week": last_w})
    if re.search(r"trend", q):
        t = trends(user_id, 14)
        if t["days_with_data"] < 2:
            msg = "There isn't enough tracked data for a trend yet (I need at least two days of check-ins)."
            return HandlerResult(facts=msg, fallback_reply=msg, data=t)
        tr = t["trend"]
        msg = (f"Trends over the last 14 days ({t['days_with_data']} days with data): focus ratio "
               f"{tr['focus_ratio_percent']['direction']}, productive time {tr['productive_minutes']['direction']}, "
               f"learning {tr['learning_minutes']['direction']}, distraction {tr['distraction_minutes']['direction']}.")
        return HandlerResult(facts="MEASURED: " + msg, fallback_reply=msg, data=t)
    if re.search(r"wast|where (am i|did i) (lose|losing)", q):
        w = time_wastage(user_id, today - timedelta(days=6), today)
        if not w["occurrences"]:
            msg = ("No check-ins were classified as Distraction in the last 7 days. (Missed check-ins and breaks "
                   "are not counted as wasted time.)")
        else:
            hours = ", ".join(f"{h} ({n}x)" for h, n in sorted(w["by_hour"].items(), key=lambda x: -x[1])[:3])
            msg = (f"In the last 7 days, {_fmt_h(w['distraction_minutes'])} was recorded as distraction "
                   f"({w['occurrences']} check-in(s)). Most often at: {hours}. Missed check-ins and breaks are not "
                   "counted as wasted time.")
        return HandlerResult(facts="MEASURED: " + msg, fallback_reply=msg, data=w)
    if re.search(r"focus (score|ratio)", q):
        m = compute_daily(user_id, today)
        w = weekly(user_id, today)["measured"]
        if m["focus_ratio_percent"] is None and w["focus_ratio_percent"] is None:
            msg = ("I can't calculate a focus ratio yet — no time has been tracked. (It's measured as productive + "
                   "learning time divided by tracked time; I never estimate it.)")
        else:
            msg = (f"Focus ratio (productive + learning ÷ tracked time): today {_pct(m['focus_ratio_percent'])}, "
                   f"this week {_pct(w['focus_ratio_percent'])}.")
        return HandlerResult(facts="MEASURED: " + msg, fallback_reply=msg,
                             data={"today": m["focus_ratio_percent"], "week": w["focus_ratio_percent"]})
    return None


@register_intent("PRODUCTIVITY_REPORT")
def _report_handler(user_id, session_id, message, cls, language):
    special = _special_report(user_id, message)
    if special:
        return special
    ent = cls.get("entities", {})
    period = ent.get("period") or "daily"
    if period in ("weekly", "monthly"):
        res = weekly(user_id, today_local()) if period == "weekly" else monthly(user_id, today_local())
        m = res["measured"]
        if not m["tracked_minutes"] and not m["missed_checkins"]:
            msg = f"There is no tracked activity data for this {period[:-2]} yet, so I can't analyse it."
            return HandlerResult(facts=msg + " Do NOT invent numbers.", fallback_reply=msg, data=res)
        mins = m["minutes"]
        facts = (f"MEASURED {period} data ({m['start_date']} to {m['end_date']}, {m['days_with_tracked_data']} tracked days): "
                 f"productive {_fmt_h(mins['productive_work'])}, learning {_fmt_h(mins['learning'])}, "
                 f"distraction {_fmt_h(mins['distraction'])}, breaks {_fmt_h(mins['break'])}, personal "
                 f"{_fmt_h(mins['personal_activity'])}, unclassified {_fmt_h(mins['unclassified'])}; missed check-ins "
                 f"{m['missed_checkins']} (unknown time, not wasted); focus ratio {m['focus_ratio_percent']}%; "
                 f"schedule adherence {m['adherence_percent']}%. Frequently incomplete: "
                 f"{', '.join(x['activity'] for x in m['most_often_incomplete']) or 'none'}.")
        return HandlerResult(facts=facts, data=res, fallback_reply=facts.replace("MEASURED", "Your"),
                             extra_instructions="Report the measured numbers first, then clearly label 1-3 suggestions "
                                                "as suggestions.")
    from ..utils.validators import parse_date as _pd
    d = today_local()
    if ent.get("date"):
        try:
            d = min(_pd(ent["date"]), today_local())
        except ValidationError:
            pass
    m = compute_daily(user_id, d)
    if not m["tracked_minutes"] and not m["missed_checkins"]:
        msg = f"I don't have any activity check-ins for {d:%d %b} yet, so there's nothing to analyse."
        return HandlerResult(facts=msg + " Do NOT invent numbers.", fallback_reply=msg, data={"measured": m})
    mins = m["minutes"]
    pva = m["plan_vs_actual"]
    done = [p["planned"]["activity"] for p in pva if p["status"] == "completed"]
    notdone = [p["planned"]["activity"] for p in pva if p["status"] == "incomplete"]
    facts = (f"MEASURED data for {d:%A %d %b}: productive {_fmt_h(mins['productive_work'])}, learning "
             f"{_fmt_h(mins['learning'])}, distraction {_fmt_h(mins['distraction'])}, breaks {_fmt_h(mins['break'])}, "
             f"personal {_fmt_h(mins['personal_activity'])}, unclassified {_fmt_h(mins['unclassified'])}. Missed "
             f"check-ins: {m['missed_checkins']} (unknown time, not wasted). Planned tasks completed: "
             f"{', '.join(done) or 'none'}; not completed: {', '.join(notdone) or 'none'}; adherence "
             f"{m['adherence_percent'] if m['adherence_percent'] is not None else 'n/a'}%.")
    recs = _rule_recommendations(m)
    return HandlerResult(facts=facts, data={"measured": m}, fallback_reply=facts.replace("MEASURED data", "Your data")
                         + (" Suggestion: " + recs[0] if recs else ""),
                         extra_instructions="Give the measured numbers first (e.g. 'You spent 5 hours on productive "
                                            "work'), then 1-3 clearly labelled suggestions for tomorrow.")

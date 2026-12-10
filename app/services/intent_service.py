"""Intent classification for the central chatbot.

AI classification (JSON mode) is preferred; a deterministic keyword classifier is used when the AI
is unavailable or returns invalid output. The output is ALWAYS validated here; downstream services
re-validate any entity before touching the database.
"""
import logging
import re

from ..utils.date_extraction import (extract_date_reference, extract_shift, extract_time_window, extract_times,
                                     invalid_times, strip_dates)
from ..utils.datetime_utils import now_local, today_local
from ..utils.errors import AIServiceError, ValidationError
from ..utils.validators import parse_date, parse_time
from . import ai_service, intent_rules

log = logging.getLogger(__name__)

INTENTS = (
    "GENERAL_CHAT", "TODAY_PLAN", "CURRENT_ACTIVITY", "NEXT_ACTIVITY", "TOMORROW_PLAN", "SCHEDULE_QUERY_TIME",
    "WEEK_PLAN", "SCHEDULE_UPDATE", "ACTIVITY_CHECKIN", "DAILY_GOALS", "PRODUCTIVITY_REPORT",
    "PERSONAL_MEMORY_QUERY", "MEMORY_SAVE", "MOTIVATION",
    # deterministic-capable intents added for offline (no OpenAI) operation
    "GREETING", "PROFILE_QUERY", "FREE_TIME", "FOCUS_HELP", "LEARNING_PROGRESS", "SCHEDULE_ADD", "ACTIVITY_COMPLETE",
    "SMALL_TALK", "APP_HELP", "TRACKER_QUERY", "MEMORY_FORGET",
)

_SCHEMA = (
    '{"intent": one of ' + "|".join(INTENTS) + ', "confidence": 0..1, '
    '"entities": {"date": "YYYY-MM-DD or null", "time": "HH:MM 24h or null", '
    '"activity": "string or null", "new_start_time": "HH:MM or null", "new_end_time": "HH:MM or null", '
    '"new_date": "YYYY-MM-DD or null", "new_activity": "string or null", "reason": "string or null", '
    '"period": "daily|weekly|monthly|null", "checkin_text": "string or null", '
    '"goals": ["string"], "memory_text": "string or null", "memory_category": "string or null"}}'
)

_PROMPT = """You classify messages sent to a personal productivity assistant. Users write English, Tamil, or Tanglish.
Current local date/time ({tz}): {now} ({weekday}).
Intents:
- TODAY_PLAN: asks for today's plan/schedule ("what is my plan today", "inniki enna plan").
- CURRENT_ACTIVITY: what should I do now / what's scheduled right now ("ippo enna pannanum").
- SCHEDULE_QUERY_TIME: asks what is scheduled at a specific time ("what at 1 PM", "1 PM ku enna"). If they say "now is 1 PM" treat as SCHEDULE_QUERY_TIME with that time.
- NEXT_ACTIVITY: next/upcoming task.
- TOMORROW_PLAN: tomorrow's plan.
- WEEK_PLAN: this week's schedule.
- SCHEDULE_UPDATE: asks to change/move/rename/cancel a schedule entry. Extract the existing activity, date, and new values. Resolve relative dates to YYYY-MM-DD. If only a new start time is given, leave new_end_time null.
- ACTIVITY_CHECKIN: reports what they did in a past hour ("I worked on API integration for the last hour").
- DAILY_GOALS: states today's goals/priorities. Put each goal in entities.goals.
- PRODUCTIVITY_REPORT: asks how productive they were / report / analysis; set period.
- PERSONAL_MEMORY_QUERY: asks what the assistant knows/remembers about them.
- MEMORY_SAVE: explicitly asks to remember/save a personal fact ("remember that..."); put the fact in memory_text and a category (preference|career|skill|interest|goal|learning|important_info|other).
- MOTIVATION: asks for motivation or encouragement.
- GREETING: only a greeting (hi, hello, vanakkam). If a question follows the greeting, classify the question.
- PROFILE_QUERY: asks about themselves: name, identity, background, profession, company, experience, skills, interests or projects ("what is my name", "who am I", "tell me about myself", "which project am I working on").
- FREE_TIME: asks when they are free / free slots on a day.
- FOCUS_HELP: asks for help focusing or concentrating.
- LEARNING_PROGRESS: what to learn today, learning progress, what they learned on a day, which topics/technologies they are learning.
- SCHEDULE_ADD: asks to add/create a new schedule entry; put its name in activity, its date in date and times in new_start_time/new_end_time.
- ACTIVITY_COMPLETE: says a scheduled activity/task is done/completed; put the activity name in activity.
- SMALL_TALK: how are you, what can you do, jokes, something interesting, thanks, how is my day going.
- APP_HELP: how an app feature works (Activity Tracker, Productivity, Personal Memory, Schedule Assistant, upload, settings).
- TRACKER_QUERY: what they completed/tracked, hours tracked, pending activities, missed check-ins.
- MEMORY_FORGET: asks to forget/delete a saved personal memory; put the topic in memory_text.
- GENERAL_CHAT: anything else (general knowledge, writing help, explanations), including statements sharing personal background ("I am X, I work at Y, I am learning Z").
Times like "1 PM" -> "13:00", "1:30" in daytime context -> "13:30" when clearly afternoon."""


def classify(message: str, use_ai: bool = True) -> dict:
    ai = ai_service.get_ai()
    if use_ai and ai.is_available():
        now = now_local()
        try:
            data = ai.chat_json(
                _PROMPT.format(now=now.strftime("%Y-%m-%d %H:%M"), weekday=now.strftime("%A"), tz=now.tzinfo),
                [{"role": "user", "content": message}], schema_hint=_SCHEMA,
            )
            result = _sanitize(data)
            if result:
                result["source"] = "ai"
                return apply_date_reference(message, result)
        except AIServiceError as exc:
            log.warning("AI intent classification failed, using keyword fallback: %s", exc.message)
    result = keyword_classify(message)
    result["source"] = "keyword"
    return apply_date_reference(message, result)


_DAY_PLAN_INTENTS = {"TODAY_PLAN", "TOMORROW_PLAN", "CURRENT_ACTIVITY", "NEXT_ACTIVITY", "GENERAL_CHAT"}
# Words that make a dated question about the user's OWN plan. Bare "what/show/list" are not enough:
# "what happened on 15 August 1947?" is a general question, not a schedule lookup.
_PLAN_WORDS = re.compile(r"\b(plan|plans|schedule|schedules|activit\w*|tasks?|agenda|timetable|enna|"
                         r"what do i have|what am i doing|what('s| is) on|am i free|my (day|morning|afternoon|evening)|"
                         r"திட்டம்|என்ன)\b|திட்ட|என்ன", re.I)


def apply_schedule_details(message: str, result: dict) -> dict:
    """Deterministic details of a schedule change, for AI and keyword results alike:
    - time_errors: times the user wrote that are not valid ("25 PM") -> the handler reports them, never guesses;
    - shift_minutes: a relative move ("30 minutes later", "prepone by 1 hour"); the AI cannot compute the new
      times itself (it does not know the entry), so any new_start/new_end it guessed are replaced by the shift."""
    if result.get("intent") not in ("SCHEDULE_UPDATE", "SCHEDULE_ADD"):
        return result
    ent = result.setdefault("entities", {})
    errors = invalid_times(message)
    if errors:
        ent["time_errors"] = errors
    if result["intent"] == "SCHEDULE_UPDATE":
        shift = extract_shift(message)
        if shift:
            ent["shift_minutes"] = shift
            ent.pop("new_start_time", None)
            ent.pop("new_end_time", None)
    return result


def apply_date_reference(message: str, result: dict) -> dict:
    """Attach the requested date AND part of day (morning/afternoon/evening/night or an explicit
    "between 2 PM and 6 PM" range). Deterministic; works with or without AI."""
    result = apply_schedule_details(message, result)
    result = _apply_date(message, result)
    window = extract_time_window(message)
    if not window:
        return result
    ent = result.setdefault("entities", {})
    ent["window_name"] = window["name"]
    ent["window_start"] = window["start"].strftime("%H:%M")
    ent["window_end"] = window["end"].strftime("%H:%M")
    ent["window_label"] = window["label"]
    # "Dec 7 in the morning": only a date + period + filler words is also a plan question.
    leftover = strip_dates(message).replace(window["text"], " ", 1)
    # Question filler ("what about afternoon?", "and the evening?") is also allowed around the period.
    leftover = re.sub(r"(?i)\b(in|the|on|at|during|for|my|of|this|today|tomorrow|tonight|what|about|how|and|"
                      r"what's|whats|is|there|any|anything|then|also)\b", " ", leftover)
    plan_question = bool(_PLAN_WORDS.search(message)) or not re.sub(r"[\W_]+", "", leftover)
    if result["intent"] in _DAY_PLAN_INTENTS | {"SCHEDULE_QUERY_TIME"} and plan_question:
        # A period/range question is a filtered day plan; a single time picked from the range is dropped.
        result["intent"] = "TODAY_PLAN"
        ent.pop("time", None)
    return result


def _apply_date(message: str, result: dict) -> dict:
    """Deterministically attach the date the user asked about (works with or without AI).

    An explicitly written date always wins over an AI/keyword guess, and is never replaced by today.
    Invalid dates are reported as `date_error` so handlers can say so instead of using today.
    """
    ent = result.setdefault("entities", {})
    # Never trust an AI-supplied date string blindly.
    for key in ("date", "new_date", "start_date", "end_date"):
        raw = ent.get(key)
        if not raw:
            continue
        try:
            ent[key] = parse_date(raw).isoformat()
        except ValidationError:
            ent.pop(key)
            ent["date_error"] = f"'{raw}' is not a valid date."
    ref = extract_date_reference(message, today_local())
    if not ref:
        return result
    ent.pop("date_error", None)  # the user's own words take precedence over a bad AI value
    intent = result["intent"]
    if ref["kind"] == "error":
        ent.pop("date", None)
        ent["date_error"] = ref["reason"]
        # "Feb 30 2026 plan?" is still a plan question: the handler reports the bad date.
        if intent in _DAY_PLAN_INTENTS and _PLAN_WORDS.search(message) and not ent.get("time"):
            result["intent"] = "TODAY_PLAN"
        return result
    if ref["kind"] == "range":
        ent["start_date"], ent["end_date"] = ref["start"].isoformat(), ref["end"].isoformat()
        ent.pop("date", None)
        if intent in _DAY_PLAN_INTENTS | {"WEEK_PLAN"} and _PLAN_WORDS.search(message):
            result["intent"] = "WEEK_PLAN"
        return result
    d = ref["date"]
    ent["date"] = d.isoformat()
    if ref.get("weekday_assumed"):
        ent["date_assumption"] = f"'{ref['text']}' was read as {d:%A, %d %B %Y}"
    # A date-specific plan question (or a message that is just a date) is a day-plan query,
    # whatever word ("today", "now"...) a guess latched onto.
    date_only = not re.sub(r"[\W_]+", "", message.replace(ref["text"], "", 1))
    if intent in _DAY_PLAN_INTENTS and (_PLAN_WORDS.search(message) or date_only) and not ent.get("time"):
        result["intent"] = "TODAY_PLAN"
    return result


_TIME_KEYS = ("time", "new_time", "old_time", "start_time", "end_time", "new_start_time", "new_end_time")


def _sanitize(data: dict) -> dict | None:
    intent = str(data.get("intent", "")).upper().strip()
    if intent not in INTENTS:
        return None
    entities = data.get("entities") if isinstance(data.get("entities"), dict) else {}
    clean = {}
    for k, v in entities.items():
        if isinstance(v, str):
            v = v.strip()[:500]
            if v and v.lower() not in ("null", "none"):
                clean[k] = v
        elif isinstance(v, list):
            clean[k] = [str(x).strip()[:500] for x in v if str(x).strip()][:10]
    # Never trust an AI-supplied time: an unparsable value ("25:99", "evening") is dropped, a valid
    # one is normalised to HH:MM so handlers compare like with like.
    for key in _TIME_KEYS:
        if key in clean:
            try:
                clean[key] = parse_time(clean[key], key).strftime("%H:%M")
            except (ValidationError, TypeError, ValueError):
                clean.pop(key)
    try:
        conf = max(0.0, min(1.0, float(data.get("confidence", 0.5))))
    except (TypeError, ValueError):
        conf = 0.5
    return {"intent": intent, "confidence": conf, "entities": clean}


_TIME_RE = re.compile(r"\b(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm|a\.m\.|p\.m\.)?", re.I)

# Questions about the user's own name/identity (single definition lives in intent_rules).
NAME_QUESTION = re.compile(intent_rules.NAME_QUESTION, re.I)
_GREETING_RE = intent_rules.GREETING_RE


def keyword_classify(message: str) -> dict:
    """Deterministic intent detection (no AI). A leading greeting is answered together with the question."""
    g = _GREETING_RE.match(message)
    if g:
        rest = message[g.end():].strip()
        if not re.sub(r"[\W_]+", "", rest):
            return {"intent": "GREETING", "confidence": 0.9, "entities": {}}
        result = _keyword_classify(rest)
        result["entities"]["greeting"] = True
        return result
    return _keyword_classify(message)


def _change_entities(message: str, intent: str) -> dict:
    """Times for add/move requests: 'from X to Y' -> old X, new Y; 'to/at/ku Y' -> new Y; 'X-Y PM' -> range."""
    ent: dict = {}
    window = extract_time_window(message)
    # For a move, "from 1 PM to 1:30 PM" is old -> new start, not a new 30-minute range.
    if window and intent == "SCHEDULE_UPDATE" and re.match(r"(?i)(from|between)\b", window["text"]):
        window = None
    if window and window["name"] == "custom":
        ent["new_start_time"], ent["new_end_time"] = window["start"].strftime("%H:%M"), window["end"].strftime("%H:%M")
        times = []
    else:
        times = extract_times(message)
    olds = [t for t in times if t["prefix"] == "from"]
    news = [t for t in times if t["prefix"] in ("to", "at", "ku", "->", "by")] or [t for t in times if t not in olds]
    if news:
        ent["new_start_time"] = news[-1]["time"].strftime("%H:%M")
    if olds and intent == "SCHEDULE_UPDATE":
        ent["time"] = olds[0]["time"].strftime("%H:%M")
    if intent == "SCHEDULE_ADD":
        ent["activity"] = _add_activity_name(message)
    if intent == "SCHEDULE_UPDATE":
        hint = _update_activity_hint(message)
        if hint:
            ent["activity"] = hint
    return ent


_UPDATE_FILLER = re.compile(
    r"(?i)\b(please|change|move|reschedule|shift|postpone|prepone|cancel|remove|delete|drop|maathu|mathu|maathunga|"
    r"pannu|pannunga|time|timing|today|tomorrow|tonight|my|the|a|an|to|from|at|on|for|ku|kku|schedule|plan|"
    r"activity|activities|entry|slot|session|it|this|that|inniki|naalaiku|morning|afternoon|evening|night|"
    # relative moves and "all" ("push gym by 30 minutes", "cancel all my meetings"): not part of the name
    r"push|delay|by|later|earlier|early|sooner|back|ahead|forward|instead|half|an hour|hours?|hrs?|minutes?|mins?|"
    r"one|two|three|all|both|everything|of them|\d+)\b")


def _update_activity_hint(message: str) -> str | None:
    """Words left after removing verbs, dates, times and filler: 'Today lunch time 1:30 PM ku change pannu' -> 'lunch'."""
    text = strip_dates(message)
    window = extract_time_window(message)
    if window and window["name"] == "custom":
        text = text.replace(window["text"], " ")
    for t in extract_times(text):
        text = text.replace(t["text"], " ")
    text = re.sub(r"\s+", " ", _UPDATE_FILLER.sub(" ", text)).strip(" ,.-:;!?")
    return text or None


_ADD_FILLER = re.compile(
    r"(?i)\b(please|add|create|book|insert|put|set up|schedule|a|an|my|new|activity|task|event|entry|to|in|on|at|for|"
    r"from|till|until|today|tomorrow|tonight|calendar|plan|pannu|serthu|sethu|ku|and)\b")


def _add_activity_name(message: str) -> str | None:
    text = strip_dates(message)
    window = extract_time_window(message)
    if window and window["name"] == "custom":
        text = text.replace(window["text"], " ")
    for t in extract_times(text):
        text = text.replace(t["text"], " ")
    text = re.sub(r"(?i)\b(day after tomorrow|tomorrow|today|naalaiku|inniki|morning|afternoon|evening|night)\b", " ", text)
    text = re.sub(r"\s+", " ", _ADD_FILLER.sub(" ", text)).strip(" ,.-:;!?")
    return text[:255] or None


def _keyword_classify(message: str) -> dict:
    text = message.lower()
    entities: dict = {}
    m = _TIME_RE.search(strip_dates(text))  # "07.12.2026" must not become the time 19:12
    if m and (m.group(3) or m.group(2)):
        hour = int(m.group(1))
        minute = int(m.group(2) or 0)
        mer = (m.group(3) or "").replace(".", "")
        if mer == "pm" and hour < 12:
            hour += 12
        elif mer == "am" and hour == 12:
            hour = 0
        elif not mer and 1 <= hour <= 7:
            hour += 12
        if 0 <= hour <= 23 and 0 <= minute <= 59:
            entities["time"] = f"{hour:02d}:{minute:02d}"
    intent, score, ranked = intent_rules.best_intent(message)
    if intent != "GENERAL_CHAT":
        if intent in ("SCHEDULE_ADD", "SCHEDULE_UPDATE"):
            entities.pop("time", None)  # the first time in a change request is not a lookup time
            entities.update(_change_entities(message, intent))
        if intent in ("CURRENT_ACTIVITY", "TODAY_PLAN") and "time" in entities:
            intent = "SCHEDULE_QUERY_TIME"
        if intent == "PRODUCTIVITY_REPORT":
            entities["period"] = "weekly" if "week" in text else "monthly" if "month" in text else "daily"
        return {"intent": intent, "confidence": round(min(0.95, 0.4 + 0.1 * score), 2), "entities": entities,
                "candidates": [c[0] for c in ranked[:3]]}
    # "what at 1 PM?" / "what do I have at 3?" is a schedule lookup; "what happened at 9 PM in the
    # news?" is not, so a bare "what" needs the user (I/my/me) or a schedule word next to the time.
    if "time" in entities and (re.search(r"\b(enna|supposed)\b", text) or (
            re.search(r"\bwhat\b", text) and (re.search(r"\b(i|my|me|scheduled|planned|activit\w*|tasks?|plan|schedule)\b", text)
                                             or re.fullmatch(r"\s*what('s| is)?\s+(at|@)\s+[\d:.\sapm]+\??\s*",
                                                             text)))):
        return {"intent": "SCHEDULE_QUERY_TIME", "confidence": 0.5, "entities": entities}
    return {"intent": "GENERAL_CHAT", "confidence": 0.4, "entities": entities}

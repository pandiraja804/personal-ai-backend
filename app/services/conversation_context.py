"""Conversation context for follow-up questions, and splitting of two-part messages.

Context is a small structured dict saved in the assistant message's existing `metadata` JSON
(no schema change), scoped to one chat session (so never shared across conversations or users):
    {"intent": "TODAY_PLAN", "date": "2026-12-07", "window": {...} | None,
     "last_item": {"date": "2026-12-07", "start": "14:00", "end": "18:00", "activity": "..."} | None}

Rules:
- Only schedule-type answers leave context behind.
- Only follow-up-shaped messages use it ("what about afternoon?", "and tomorrow?", "anything after that?",
  or a message that is just a date/period). An unrelated question ("motivate me") never inherits anything.
- A follow-up changes only the dimension it mentions: a new period keeps the date; a new date keeps the period.
"""
import re

from sqlalchemy import select

from ..extensions import db
from ..models import ChatMessage
from ..utils.date_extraction import extract_date_reference, extract_time_window, strip_dates
from ..utils.datetime_utils import today_local
from . import intent_rules

SCHEDULE_INTENTS = {"TODAY_PLAN", "TOMORROW_PLAN", "WEEK_PLAN", "SCHEDULE_QUERY_TIME", "CURRENT_ACTIVITY",
                    "NEXT_ACTIVITY", "FREE_TIME"}
_FOLLOWUP_START = re.compile(r"^(what about|how about|and what about|and|also|then|what of|same for|ok and|okay and|"
                             r"and how about|innum|apram|appuram)\b", re.I)
_AFTER_THAT = re.compile(r"\bafter (that|this|it)\b|\bthen what\b|\banything (else )?after\b|\bwhat comes (next|after)\b", re.I)
_FILLER = re.compile(r"(?i)\b(what|about|how|and|also|then|the|my|in|on|at|for|of|is|are|there|any|anything|plan|plans|"
                     r"schedule|activities|activity|show|me|please|ok|okay|enna|same|innum|apram|appuram|what's|whats)\b")


def previous_context(session_id: int) -> dict | None:
    last = db.session.scalar(select(ChatMessage).where(ChatMessage.session_id == session_id,
                                                       ChatMessage.role == "assistant")
                             .order_by(ChatMessage.id.desc()).limit(1))
    ctx = (last.meta or {}).get("context") if last else None
    return ctx if isinstance(ctx, dict) else None


def is_followup(message: str) -> bool:
    t = intent_rules.normalize(message)
    if _FOLLOWUP_START.match(t) or _AFTER_THAT.search(t):
        return True
    return is_bare_time_reference(message)


def is_bare_time_reference(message: str) -> bool:
    """Only a date / period plus filler words ("afternoon?", "what about tomorrow evening", "dec 8?")."""
    t = intent_rules.normalize(message)
    has_time_ref = bool(extract_date_reference(message, today_local()) or extract_time_window(message))
    leftover = strip_dates(t)
    w = extract_time_window(message)
    if w:
        leftover = leftover.replace(w["text"].lower(), " ")
    leftover = re.sub(r"(?i)\b(today|tomorrow|yesterday|tonight|morning|afternoon|evening|night|next|this|week|"
                      r"monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b", " ", leftover)
    leftover = _FILLER.sub(" ", leftover)
    return has_time_ref and not re.sub(r"[\W_]+", "", leftover)


def apply_followup(message: str, cls: dict, prev: dict | None) -> dict:
    """Fill in only the missing dimensions of a schedule follow-up from the previous turn."""
    if not prev or prev.get("intent") not in SCHEDULE_INTENTS or not is_followup(message):
        return cls
    if cls.get("intent") not in SCHEDULE_INTENTS | {"GENERAL_CHAT"}:
        return cls  # e.g. "and motivate me" -> not a schedule follow-up
    t = intent_rules.normalize(message)
    if cls.get("intent") == "GENERAL_CHAT" and not (_AFTER_THAT.search(t) or is_bare_time_reference(message)):
        return cls  # "and what about the history of Rome?" is a new general question, not a schedule follow-up
    ent = cls.setdefault("entities", {})

    if _AFTER_THAT.search(t) and (prev.get("last_item") or prev.get("date")):
        li = prev.get("last_item")
        cls["intent"] = "NEXT_ACTIVITY"
        if li:
            ent["after_date"], ent["after_time"] = li["date"], li["end"]
        else:  # previous answer was empty: continue after the period that was shown (or after that day)
            w = prev.get("window") or {}
            end = w.get("end") if w.get("end") and w.get("end") > (w.get("start") or "") else "23:59"
            ent["after_date"], ent["after_time"] = prev["date"], end
        cls["followup"] = True
        return cls

    has_new_date = bool(ent.get("date") or ent.get("start_date"))
    has_new_window = bool(ent.get("window_start"))
    if not has_new_date and prev.get("date"):
        ent["date"] = prev["date"]
    if has_new_date and not has_new_window and prev.get("window"):
        w = prev["window"]
        ent.update({"window_name": w["name"], "window_start": w["start"], "window_end": w["end"],
                    "window_label": w["label"]})
    if cls["intent"] in ("GENERAL_CHAT", "CURRENT_ACTIVITY", "NEXT_ACTIVITY", "TOMORROW_PLAN"):
        cls["intent"] = "FREE_TIME" if prev["intent"] == "FREE_TIME" else "TODAY_PLAN"
    if prev["intent"] == "FREE_TIME" and cls["intent"] == "TODAY_PLAN":
        cls["intent"] = "FREE_TIME"
    if ent.get("start_date") and cls["intent"] == "TODAY_PLAN":
        cls["intent"] = "WEEK_PLAN"
    cls["followup"] = True
    return cls


def build_context(intent: str, cls: dict, data: dict | None) -> dict | None:
    """Structured context to remember after a schedule answer (None for everything else).
    Also kept for the dialogue hook in assistant_service:
      {"intent", "clarify": {...}}       the assistant asked "which one?" / "change it to what?"
      {"intent", "awaiting": "confirmation" | "resolved"}   a yes/no question was asked / answered"""
    if data and isinstance(data.get("clarify"), dict):
        return {"intent": intent, "clarify": data["clarify"], "date": data["clarify"].get("date")}
    if data and data.get("status") == "pending_confirmation":
        return {"intent": intent, "awaiting": "confirmation"}
    if intent == "CONFIRMATION" and data and (data.get("confirmed") or data.get("cancelled")):
        return {"intent": intent, "awaiting": "resolved"}
    if intent not in SCHEDULE_INTENTS or not data:
        return None
    ent = cls.get("entities", {})
    ctx = {"intent": intent, "date": None, "window": None, "last_item": None}
    ctx["date"] = data.get("requested_date") or data.get("date") or ent.get("date")
    if data.get("time_window"):
        ctx["window"] = data["time_window"]
    elif ent.get("window_start"):
        ctx["window"] = {"name": ent.get("window_name"), "start": ent["window_start"], "end": ent["window_end"],
                         "label": ent.get("window_label")}
    items = []
    if isinstance(data.get("schedule"), dict):
        items = data["schedule"].get("items") or []
    elif isinstance(data.get("next"), list):
        items = data["next"][:1]
    elif isinstance(data.get("items"), list):
        items = data["items"]
    elif isinstance(data.get("current"), list) and data["current"]:
        items = data["current"]
    if items:
        last = items[-1]
        ctx["last_item"] = {"date": last.get("date") or ctx["date"], "start": last.get("start_time"),
                            "end": last.get("end_time"), "activity": last.get("activity")}
        ctx["date"] = ctx["date"] or last.get("date")
    return ctx


_SPLIT = re.compile(r"\s*(?:,\s*)?\b(?:and then|then|and also|also)\b\s*|\s*;\s*", re.I)


# Intents that change data. Only one change per message is carried out (each may need its own
# confirmation, and a half-applied pair is confusing); the chat tells the user to send the rest separately.
WRITE_INTENTS = {"SCHEDULE_ADD", "SCHEDULE_UPDATE", "SCHEDULE_DELETE", "MEMORY_FORGET", "MEMORY_SAVE"}


def split_compound(message: str) -> list[str] | None:
    """'Tell me a joke, then what is next on my schedule' -> two parts, when each part is clearly a
    different supported intent. Returns None for ordinary single questions."""
    parts = [p.strip(" ,.") for p in _SPLIT.split(message) if p and p.strip(" ,.")]
    if len(parts) < 2 or len(parts) > 3:
        return None
    intents = [intent_rules.best_intent(p) for p in parts]
    if any(i[0] == "GENERAL_CHAT" for i in intents) or len({i[0] for i in intents}) != len(intents):
        return None
    return parts

"""Module 6 – Personal profile and user-controlled memories.

Memories are only created explicitly (REST API or an explicit "remember that ..." chat request).
`relevant_memories()` is the single retrieval point; replace its body with vector search
(e.g. ChromaDB keyed by personal_memories.id) to add RAG later without schema changes.
"""
import re

from sqlalchemy import or_, select

from ..extensions import db
from ..models import PersonalMemory, User, UserProfile
from ..models.memory import MEMORY_CATEGORIES
from ..models.user import LANGUAGES
from ..utils.errors import NotFoundError, ValidationError
from ..utils.validators import like_pattern
from .chat_service import HandlerResult, register_context_provider, register_intent

MAX_LIST_ITEMS = 50
MAX_MEMORIES_IN_CONTEXT = 8


# ---------------------------------------------------------------- profile

def get_profile(user_id: int) -> UserProfile:
    p = db.session.scalar(select(UserProfile).where(UserProfile.user_id == user_id))
    if not p:
        p = UserProfile(user_id=user_id)
        db.session.add(p)
        db.session.commit()
    return p


def _str_list(v, field):
    if not isinstance(v, list) or len(v) > MAX_LIST_ITEMS:
        raise ValidationError(f"'{field}' must be a list of at most {MAX_LIST_ITEMS} strings.")
    out = []
    for x in v:
        if not isinstance(x, str) or not x.strip() or len(x) > 200:
            raise ValidationError(f"Each item in '{field}' must be a 1-200 character string.")
        if x.strip() not in out:
            out.append(x.strip())
    return out


def update_profile(user_id: int, data: dict) -> dict:
    p = get_profile(user_id)
    limits = {"full_name": 150, "occupation": 150, "career_summary": 5000, "bio": 5000}
    for f, mx in limits.items():
        if f in data:
            v = data[f]
            if v is not None and (not isinstance(v, str) or len(v) > mx):
                raise ValidationError(f"'{f}' must be a string of at most {mx} characters.")
            setattr(p, f, (v or "").strip() or None)
    for f in UserProfile.EDITABLE_LISTS:
        if f in data:
            setattr(p, f, _str_list(data[f], f))
    if "preferences" in data:
        prefs = data["preferences"]
        if not isinstance(prefs, dict) or len(prefs) > 50:
            raise ValidationError("'preferences' must be an object with at most 50 keys.")
        for k, v in prefs.items():
            if len(str(k)) > 100 or not isinstance(v, (str, int, float, bool)) or len(str(v)) > 500:
                raise ValidationError("Preference values must be short strings, numbers or booleans.")
        p.preferences = prefs
    user = db.session.get(User, user_id)
    if "name" in data:
        if not isinstance(data["name"], str) or not data["name"].strip() or len(data["name"]) > 120:
            raise ValidationError("'name' must be a 1-120 character string.")
        user.name = data["name"].strip()
    if "preferred_language" in data:
        if data["preferred_language"] not in LANGUAGES:
            raise ValidationError(f"'preferred_language' must be one of {', '.join(LANGUAGES)}.")
        user.preferred_language = data["preferred_language"]
    db.session.commit()
    return profile_dict(user_id)


def profile_dict(user_id: int) -> dict:
    user = db.session.get(User, user_id)
    return {"user": user.to_dict(), "profile": get_profile(user_id).to_dict()}


# ---------------------------------------------------------------- memories

def _validate_memory(data: dict, partial: bool = False) -> dict:
    out = {}
    if "category" in data or not partial:
        if data.get("category") not in MEMORY_CATEGORIES:
            raise ValidationError(f"'category' must be one of {', '.join(MEMORY_CATEGORIES)}.")
        out["category"] = data["category"]
    if "content" in data or not partial:
        c = data.get("content")
        if not isinstance(c, str) or not c.strip() or len(c) > 5000:
            raise ValidationError("'content' must be a 1-5000 character string.")
        out["content"] = c.strip()
    if "title" in data or not partial:
        t = data.get("title") or (out.get("content", "")[:80] if not partial else None)
        if not isinstance(t, str) or not t.strip() or len(t) > 200:
            raise ValidationError("'title' must be a 1-200 character string.")
        out["title"] = t.strip()
    if "importance" in data:
        if not isinstance(data["importance"], int) or not 1 <= data["importance"] <= 5:
            raise ValidationError("'importance' must be an integer 1-5.")
        out["importance"] = data["importance"]
    if "tags" in data:
        out["tags"] = _str_list(data["tags"] or [], "tags")
    if "is_active" in data:
        if not isinstance(data["is_active"], bool):
            raise ValidationError("'is_active' must be a boolean.")
        out["is_active"] = data["is_active"]
    return out


def create_memory(user_id: int, data: dict, source: str = "user") -> PersonalMemory:
    clean = _validate_memory(data)
    dup = db.session.scalar(select(PersonalMemory).where(PersonalMemory.user_id == user_id,
                                                         PersonalMemory.content == clean["content"],
                                                         PersonalMemory.is_active.is_(True)))
    if dup:
        return dup
    m = PersonalMemory(user_id=user_id, source=source, **clean)
    db.session.add(m)
    db.session.commit()
    return m


def get_memory(user_id: int, memory_id: int) -> PersonalMemory:
    m = db.session.get(PersonalMemory, memory_id)
    if not m or m.user_id != user_id:
        raise NotFoundError(f"Memory {memory_id} not found.")
    return m


def list_memories(user_id: int, category: str | None = None, q: str | None = None,
                  include_inactive: bool = False) -> list[dict]:
    stmt = select(PersonalMemory).where(PersonalMemory.user_id == user_id)
    if category:
        if category not in MEMORY_CATEGORIES:
            raise ValidationError(f"'category' must be one of {', '.join(MEMORY_CATEGORIES)}.")
        stmt = stmt.where(PersonalMemory.category == category)
    if q:
        like = like_pattern(q.strip())
        # ilike: case-insensitive on PostgreSQL too (MySQL's default collation already was).
        stmt = stmt.where(or_(PersonalMemory.title.ilike(like, escape="\\"),
                              PersonalMemory.content.ilike(like, escape="\\")))
    if not include_inactive:
        stmt = stmt.where(PersonalMemory.is_active.is_(True))
    rows = db.session.scalars(stmt.order_by(PersonalMemory.importance.desc(), PersonalMemory.id.desc())).all()
    return [m.to_dict() for m in rows]


def update_memory(user_id: int, memory_id: int, data: dict) -> PersonalMemory:
    m = get_memory(user_id, memory_id)
    clean = _validate_memory(data, partial=True)
    if not clean:
        raise ValidationError("No valid fields to update.")
    for k, v in clean.items():
        setattr(m, k, v)
    db.session.commit()
    return m


def delete_memory(user_id: int, memory_id: int) -> None:
    db.session.delete(get_memory(user_id, memory_id))
    db.session.commit()


# ---------------------------------------------------------------- retrieval for the chatbot

# Question words must not count as "relevance" ("what do you know about my ..." matched every memory
# that happened to contain "about" or "you").
_MEMORY_STOPWORDS = {
    "the", "and", "for", "you", "your", "are", "was", "were", "what", "when", "where", "which", "who", "why", "how",
    "did", "does", "have", "has", "had", "can", "could", "should", "would", "will", "about", "tell", "told", "said",
    "say", "ask", "asked", "this", "that", "these", "those", "with", "from", "into", "out", "not", "any", "all",
    "but", "get", "got", "please", "remember", "know", "me", "my", "mine", "our", "its", "it's", "him", "her",
    "they", "them", "there", "here", "some", "just", "also", "very", "really", "today", "yesterday", "tomorrow",
}


def _content_words(text: str) -> set[str]:
    return {w for w in re.findall(r"\w{3,}", (text or "").lower()) if w not in _MEMORY_STOPWORDS}


def relevant_memories(user_id: int, message: str, limit: int = MAX_MEMORIES_IN_CONTEXT,
                      include_important: bool = True) -> list[PersonalMemory]:
    rows = db.session.scalars(select(PersonalMemory).where(PersonalMemory.user_id == user_id,
                                                           PersonalMemory.is_active.is_(True))).all()
    words = _content_words(message)
    scored = []
    for m in rows:
        overlap = len(words & _content_words(f"{m.title} {m.content} {' '.join(m.tags or [])} {m.category}"))
        score = overlap * 2 + m.importance
        if overlap or (include_important and m.importance >= 4):
            scored.append((score, m.id, m))
    scored.sort(key=lambda x: (-x[0], -x[1]))
    return [m for _, _, m in scored[:limit]]


def _profile_context(user_id: int, message: str, intent: str = "PERSONAL_MEMORY_QUERY") -> str:
    user = db.session.get(User, user_id)
    p = db.session.scalar(select(UserProfile).where(UserProfile.user_id == user_id))
    lines = []
    if user and user.name and user.name != "Default User":
        lines.append(f"Name: {user.name}")
    if p:
        for label, val in (("Full name", p.full_name), ("Occupation", p.occupation), ("Career", p.career_summary),
                           ("About", p.bio)):
            if val:
                lines.append(f"{label}: {val[:500]}")
        for label, val in (("Skills", p.skills), ("Interests", p.interests), ("Personal goals", p.personal_goals),
                           ("Learning interests", p.learning_interests)):
            if val:
                lines.append(f"{label}: {', '.join(val[:20])}")
        if p.preferences:
            lines.append("Preferences: " + "; ".join(f"{k}={v}" for k, v in list(p.preferences.items())[:20]))
    # For open-ended chat only memories related to the question are added (no unrelated memory injection).
    mems = relevant_memories(user_id, message, include_important=intent != "GENERAL_CHAT")
    if mems:
        lines.append("Saved personal memories:")
        lines += [f"- [{m.category}] {m.title}: {m.content[:300]}" for m in mems]
    if not lines:
        return ""
    return "CONTEXT – user profile & personal memories (user-provided, use naturally, don't recite):\n" + "\n".join(lines)


register_context_provider(_profile_context, {"GENERAL_CHAT", "PERSONAL_MEMORY_QUERY", "PROFILE_QUERY",
                                             "MEMORY_SAVE", "LEARNING_PROGRESS"})


# ---------------------------------------------------------------- chat intents

_RECALL_TOPIC = re.compile(r"what did i (?:tell|say to|say|ask|mention to|mention)(?: you)?\s+(?:about|regarding|on)\s+(.+)",
                           re.I)


def _chat_recall(user_id: int, message: str, cls) -> HandlerResult:
    """'What did I tell you yesterday?' -> the user's own chat messages on that date (this user only).
    'What did I tell you about my exam?' -> the user's earlier messages that mention the topic.
    The message being answered right now is never part of the answer."""
    from datetime import datetime as _dt, time as _time, timedelta as _td
    from zoneinfo import ZoneInfo

    from ..models import ChatMessage
    from ..utils.datetime_utils import get_tz, today_local
    from ..utils.validators import parse_date

    ent = cls.get("entities", {})
    current_id = cls.get("message_id")
    base = [ChatMessage.user_id == user_id, ChatMessage.role == "user"]
    if current_id:
        base.append(ChatMessage.id < current_id)
    topic_m = _RECALL_TOPIC.search(message)
    topic_words = _content_words(re.sub(r"(?i)\b(yesterday|today|last week|on .+)$", "", topic_m.group(1))) if topic_m else set()
    if topic_words and not ent.get("date"):
        topic = topic_m.group(1).strip(" ?.!")
        rows = db.session.scalars(select(ChatMessage).where(*base).order_by(ChatMessage.id.desc()).limit(500)).all()
        hits = [m for m in rows if topic_words & _content_words(m.content)
                and not re.search(r"(?i)what did i (tell|say|ask|mention)", m.content)][:10]
        if not hits:
            msg = f"I couldn't find anything you told me about {topic}."
        else:
            msg = f"Here's what you told me about {topic}:\n" + "\n".join(
                f"• {m.content[:200]}" for m in reversed(hits))
        return HandlerResult(facts=msg, fallback_reply=msg, data={"topic": topic, "messages": len(hits)})
    d = parse_date(ent["date"]) if ent.get("date") else today_local() - _td(days=1)
    tz = get_tz()
    start = _dt.combine(d, _time.min, tzinfo=tz).astimezone(ZoneInfo("UTC")).replace(tzinfo=None)
    end = start + _td(days=1)
    rows = db.session.scalars(select(ChatMessage).where(
        *base, ChatMessage.created_at >= start, ChatMessage.created_at < end).order_by(ChatMessage.id)).all()
    label = "yesterday" if d == today_local() - _td(days=1) else f"on {d:%A, %d %b %Y}"
    if not rows:
        msg = f"I don't have any messages from you {label}."
    else:
        msg = f"Here's what you told me {label}:\n" + "\n".join(f"• {m.content[:200]}" for m in rows[-15:])
    return HandlerResult(facts=msg, fallback_reply=msg, data={"date": d.isoformat(), "messages": len(rows)})


@register_intent("PERSONAL_MEMORY_QUERY")
def _memory_query(user_id, session_id, message, cls, language):
    q = message.lower()
    if re.search(r"what did i (tell|say|ask|mention)", q):
        return _chat_recall(user_id, message, cls)
    m = re.search(r"remember my (learning goals?|goals?|preferences?|skills?|interests?|career)", q)
    if m:  # only the requested kind of memory
        cat = {"learning goal": "learning", "learning goals": "learning", "goal": "goal", "goals": "goal",
               "preference": "preference", "preferences": "preference", "skill": "skill", "skills": "skill",
               "interest": "interest", "interests": "interest", "career": "career"}[m.group(1)]
        mems = [x["content"] for x in list_memories(user_id, cat)]
        p = get_profile(user_id)
        extra = {"learning": p.learning_interests, "goal": p.personal_goals, "skill": p.skills,
                 "interest": p.interests}.get(cat) or []
        items = mems + [x for x in extra if x not in mems]
        msg = (f"Yes — your {m.group(1)}:\n" + "\n".join(f"• {x}" for x in items) if items
               else f"I don't have any {m.group(1)} saved yet. Tell me \"remember that ...\" to save one.")
        return HandlerResult(facts=msg, fallback_reply=msg, data={"category": cat, "items": items})
    ctx = _profile_context(user_id, message)
    all_mems = list_memories(user_id)
    if not ctx and not all_mems:
        msg = ("I don't have any saved profile details or memories about you yet. You can tell me "
               "\"remember that ...\" or fill in your profile.")
        return HandlerResult(facts=msg + " Do NOT invent personal facts.", fallback_reply=msg)
    facts = "Everything stored about the user:\n" + "\n".join(
        f"- [{m['category']}] {m['title']}: {m['content']}" for m in all_mems[:30])
    return HandlerResult(facts=facts, data={"memories": all_mems[:30]},
                         fallback_reply="Here's what I remember:\n" + "\n".join(f"- {m['content']}" for m in all_mems[:30]),
                         extra_instructions="Summarise what you know about the user from CONTEXT only.")


@register_intent("MEMORY_FORGET")
def _memory_forget(user_id, session_id, message, cls, language):
    """Propose hiding (deactivating) a memory; it only happens after the user confirms with "yes"."""
    from datetime import timedelta as _td

    from ..models import ChatMessage, PendingAction
    from ..utils.datetime_utils import utcnow_naive

    target = None
    words = set(re.findall(r"\w{3,}", message.lower())) - {
        "forget", "that", "this", "about", "please", "delete", "remove", "memory", "information", "info", "the", "what",
        "marandhudu", "maranthudu", "you", "know", "my"}
    active = db.session.scalars(select(PersonalMemory).where(PersonalMemory.user_id == user_id,
                                                             PersonalMemory.is_active.is_(True))).all()
    if words:
        scored = sorted(((len(words & set(re.findall(r"\w{3,}", f"{m.title} {m.content}".lower()))), m.id, m)
                         for m in active), key=lambda x: (-x[0], -x[1]))
        if scored and scored[0][0] and (len(scored) == 1 or scored[0][0] > scored[1][0]):
            target = scored[0][2]
    if target is None and re.search(r"\b(this|that|it)\b", message.lower()) and session_id:
        last = db.session.scalar(select(ChatMessage).where(ChatMessage.session_id == session_id,
                                                           ChatMessage.role == "assistant", ChatMessage.intent == "MEMORY_SAVE")
                                 .order_by(ChatMessage.id.desc()).limit(1))
        mem_id = (((last.meta or {}).get("data") or {}).get("memory") or {}).get("id") if last else None
        target = db.session.get(PersonalMemory, mem_id) if mem_id else None
        if target and (target.user_id != user_id or not target.is_active):
            target = None
    if target is None:
        listing = "\n".join(f"• {m.content}" for m in active[:10])
        msg = ("Which memory should I forget? " + ("Your saved memories:\n" + listing if listing else
                                                   "You don't have any saved memories."))
        return HandlerResult(facts=msg + " Nothing was changed.", fallback_reply=msg, data={"status": "needs_target"})
    for old in db.session.scalars(select(PendingAction).where(PendingAction.user_id == user_id,
                                                              PendingAction.status == "pending")):
        old.status, old.resolved_at = "cancelled", utcnow_naive()
    action = PendingAction(user_id=user_id, session_id=session_id, action_type="memory_change",
                           payload={"operation": "forget_memory", "memory_id": target.id},
                           summary=f"Forget memory: \"{target.content[:200]}\"",
                           expires_at=utcnow_naive() + _td(minutes=15))
    db.session.add(action)
    db.session.commit()
    msg = f"Should I forget this memory: \"{target.content}\"? (yes / no)"
    return HandlerResult(facts=msg, fallback_reply=msg,
                         data={"status": "pending_confirmation", "action": action.to_dict()})


@register_intent("MEMORY_SAVE")
def _memory_save(user_id, session_id, message, cls, language):
    ent = cls.get("entities", {})
    text = ent.get("memory_text")
    if not text:
        m = re.search(r"(?:remember|note|save)(?: that| this)?[:,]?\s+(.+)", message, re.I)
        text = m.group(1).strip() if m else None
    if not text:
        msg = "What would you like me to remember?"
        return HandlerResult(facts=msg, fallback_reply=msg)
    category = ent.get("memory_category") if ent.get("memory_category") in MEMORY_CATEGORIES else "other"
    try:
        mem = create_memory(user_id, {"category": category, "content": text[:5000]}, source="chat_confirmed")
    except ValidationError as exc:
        return HandlerResult(facts=f"Could not save: {exc.message}", fallback_reply=f"I couldn't save that: {exc.message}")
    msg = f"Got it, I'll remember: \"{mem.content}\". You can view or delete it any time in your memories."
    return HandlerResult(facts="SAVED to personal memory (user explicitly asked): " + mem.content,
                         fallback_reply=msg, data={"memory": mem.to_dict()},
                         extra_instructions="Confirm briefly that this was saved and can be deleted any time.")

"""Module 1 – central chatbot orchestration.

Flow for each user message:
  1. persist the user message
  2. resolve a pending confirmation (yes/no) if one exists
  3. classify intent (AI, keyword fallback)
  3b. extract durable personal facts into long-term memory (memory_extraction.py; PostgreSQL)
  4. dispatch to the intent handler, which reads/writes the DB through validated services
     and returns FACTS (never lets the model invent data)
  5. ask the model to phrase a reply from those facts + personal context + history
     (template fallback when the AI is unavailable and the handler has a factual answer)
  6. persist the assistant reply
"""
import logging
import re
from dataclasses import dataclass, field
from typing import Callable

from sqlalchemy import func, select

from ..extensions import db
from ..models import ChatMessage, ChatSession
from ..utils.datetime_utils import now_local, utc_naive_to_local, utcnow_naive
from ..utils.errors import AIServiceError, NotFoundError, ValidationError
from ..utils.language import LANGUAGE_INSTRUCTIONS, detect_language
from ..utils.validators import like_pattern
from . import ai_service, conversation_context, intent_service

log = logging.getLogger(__name__)

MAX_MESSAGE_LEN = 4000
HISTORY_WINDOW = 12
RELEVANT_SNIPPETS = 4

_STOPWORDS = set(
    "the a an and or but is are was were be been to of in on at for with my me i you your it this that what "
    "when how can do does did have has had will would should could please about from just now today".split()
)


@dataclass
class HandlerResult:
    facts: str | None = None             # factual context injected into the prompt
    data: dict = field(default_factory=dict)  # structured data returned to the client
    fallback_reply: str | None = None    # deterministic reply if AI phrasing fails
    direct_reply: str | None = None      # reply sent verbatim (no AI phrasing)
    extra_instructions: str | None = None


# intent -> handler(user_id, session_id, message, classification, language) -> HandlerResult
INTENT_HANDLERS: dict[str, Callable[..., HandlerResult]] = {}
# Optional hook that resolves a pending confirmation; returns HandlerResult or None.
CONFIRMATION_HOOK: list[Callable[..., HandlerResult | None]] = []
# Providers of extra prompt context for the AI path: (fn(user_id, message, intent) -> str, intents it serves).
# Strict injection policy: a provider runs ONLY for the intents it declares, so e.g. memories or the schedule
# are never added to a motivation or "what is my name" answer.
CONTEXT_PROVIDERS: list[tuple[Callable[[int, str, str], str], frozenset]] = []

# Intents answered by rule-based text (no user data) vs. database-backed answers; used for `response_source`.
RULE_INTENTS = {"GREETING", "SMALL_TALK", "MOTIVATION", "FOCUS_HELP", "APP_HELP"}
# Intents that manage memories themselves (explicit save / forget): no automatic extraction on top.
NO_EXTRACTION_INTENTS = {"MEMORY_SAVE", "MEMORY_FORGET"}
# A statement that only shares personal facts is answered as a memory acknowledgement when the keyword
# classifier mapped it to one of these intents: intent -> memory categories that must have been saved
# (None = any). Questions ("What are my skills?") are never rerouted.
MEMORY_STATEMENT_INTENTS = {"ACTIVITY_COMPLETE": {"learning"}, "DAILY_GOALS": {"goal"},
                            "PROFILE_QUERY": None, "LEARNING_PROGRESS": None}


def _is_memory_statement(intent: str, message: str, saved: list[dict]) -> bool:
    if intent not in MEMORY_STATEMENT_INTENTS or "?" in message:
        return False
    from .memory_extraction import is_question
    if is_question(message):
        return False
    needed = MEMORY_STATEMENT_INTENTS[intent]
    return needed is None or any(m["category"] in needed for m in saved)


def register_context_provider(fn: Callable[[int, str, str], str], intents) -> None:
    CONTEXT_PROVIDERS.append((fn, frozenset(intents)))


def register_intent(*intents: str):
    def deco(fn):
        for i in intents:
            INTENT_HANDLERS[i] = fn
        return fn
    return deco


# ---------------------------------------------------------------- sessions

def create_session(user_id: int, title: str | None = None) -> ChatSession:
    title = (title or "New conversation").strip()[:200] or "New conversation"
    s = ChatSession(user_id=user_id, title=title)
    db.session.add(s)
    db.session.commit()
    return s


def get_session(user_id: int, session_id: int) -> ChatSession:
    s = db.session.get(ChatSession, session_id)
    if not s or s.user_id != user_id:
        raise NotFoundError(f"Chat session {session_id} not found.")
    return s


def list_sessions(user_id: int, limit: int, offset: int) -> tuple[list[dict], int]:
    counts = (select(ChatMessage.session_id, func.count(ChatMessage.id).label("n"))
              .group_by(ChatMessage.session_id).subquery())
    q = (select(ChatSession, func.coalesce(counts.c.n, 0))
         .outerjoin(counts, counts.c.session_id == ChatSession.id)
         .where(ChatSession.user_id == user_id)
         .order_by(func.coalesce(ChatSession.last_message_at, ChatSession.created_at).desc(), ChatSession.id.desc()))
    total = db.session.scalar(select(func.count()).select_from(ChatSession).where(ChatSession.user_id == user_id))
    rows = db.session.execute(q.limit(limit).offset(offset)).all()
    return [s.to_dict(message_count=n) for s, n in rows], total


def delete_session(user_id: int, session_id: int) -> None:
    s = get_session(user_id, session_id)
    db.session.delete(s)
    db.session.commit()


def get_messages(user_id: int, session_id: int, limit: int, offset: int) -> tuple[list[dict], int]:
    get_session(user_id, session_id)
    total = db.session.scalar(select(func.count()).select_from(ChatMessage).where(ChatMessage.session_id == session_id))
    rows = db.session.scalars(
        select(ChatMessage).where(ChatMessage.session_id == session_id)
        .order_by(ChatMessage.id.asc()).limit(limit).offset(offset)
    ).all()
    return [m.to_dict() for m in rows], total


def search_history(user_id: int, query: str, limit: int = 20) -> list[dict]:
    if not query or len(query.strip()) < 2:
        raise ValidationError("Query 'q' must be at least 2 characters.")
    rows = db.session.scalars(
        select(ChatMessage).where(ChatMessage.user_id == user_id,
                                  # ilike: case-insensitive on PostgreSQL too (as MySQL's collation was)
                                  ChatMessage.content.ilike(like_pattern(query.strip()), escape="\\"))
        .order_by(ChatMessage.id.desc()).limit(limit)
    ).all()
    return [m.to_dict() for m in rows]


# ---------------------------------------------------------------- context

def _keywords(text: str) -> set[str]:
    return {w for w in re.findall(r"\w{4,}", text.lower()) if w not in _STOPWORDS}


def recent_history(session_id: int, exclude_id: int | None = None) -> list[dict]:
    q = select(ChatMessage).where(ChatMessage.session_id == session_id)
    if exclude_id:
        q = q.where(ChatMessage.id != exclude_id)
    rows = db.session.scalars(q.order_by(ChatMessage.id.desc()).limit(HISTORY_WINDOW)).all()
    return [{"role": m.role, "content": m.content} for m in reversed(rows) if m.role in ("user", "assistant")]


def relevant_past_messages(user_id: int, session_id: int, message: str) -> list[str]:
    """Keyword-overlap retrieval over older conversations (other sessions). Swap for vector search later."""
    kws = _keywords(message)
    if not kws:
        return []
    candidates = db.session.scalars(
        select(ChatMessage).where(ChatMessage.user_id == user_id, ChatMessage.session_id != session_id,
                                  ChatMessage.role == "user")
        .order_by(ChatMessage.id.desc()).limit(300)
    ).all()
    scored = []
    for m in candidates:
        overlap = len(kws & _keywords(m.content))
        if overlap:
            scored.append((overlap, m.id, m))
    scored.sort(key=lambda x: (-x[0], -x[1]))
    # created_at is stored in UTC; label with the user's local (IST) date, which is what "yesterday" means to them.
    return [f"[{utc_naive_to_local(m.created_at):%Y-%m-%d}] user said: {m.content[:300]}"
            for _, _, m in scored[:RELEVANT_SNIPPETS]]


def build_system_prompt(user_id: int, message: str, language: str, session_id: int,
                        intent: str = "GENERAL_CHAT") -> str:
    now = now_local()
    parts = [
        "You are a warm, supportive Personal AI Assistant focused on productivity, planning and personal growth.",
        f"Current local date/time: {now:%A, %d %B %Y, %I:%M %p} ({now.tzinfo}).",
        LANGUAGE_INSTRUCTIONS.get(language, LANGUAGE_INSTRUCTIONS["en"]),
        "Be concise (usually 1-5 sentences), natural and helpful.",
        "STRICT RULE: never invent schedule entries, activity records, productivity numbers or personal facts. "
        "Only use information given in the CONTEXT sections. If information is missing, say so plainly.",
        "Answer the question the user actually asked. Mention their schedule, current or upcoming activities, or "
        "productivity data only when the question is about them or the CONTEXT/TASK below asks for it; "
        "for general knowledge, advice, motivation or casual chat, just answer that.",
    ]
    for provider, intents in CONTEXT_PROVIDERS:
        if intent not in intents:
            continue
        try:
            ctx = provider(user_id, message, intent)
        except Exception:  # context must never break chat
            log.exception("Context provider failed")
            ctx = ""
        if ctx:
            parts.append(ctx)
    if intent == "GENERAL_CHAT":  # earlier conversations only help open-ended chat
        snippets = relevant_past_messages(user_id, session_id, message)
        if snippets:
            parts.append("CONTEXT – relevant earlier conversations:\n" + "\n".join(snippets))
    return "\n\n".join(parts)


# ---------------------------------------------------------------- handlers (Module 1 core)

@register_intent("GENERAL_CHAT")
def _general(user_id, session_id, message, cls, language) -> HandlerResult:
    # Default only. personal_assistant_service re-registers GENERAL_CHAT (with an offline reply) and
    # MOTIVATION / GREETING / PROFILE_QUERY / FOCUS_HELP / LEARNING_PROGRESS at app start-up.
    return HandlerResult()


# ---------------------------------------------------------------- main entry

def _validate_message(message) -> str:
    if not isinstance(message, str) or not message.strip():
        raise ValidationError("'message' is required and must be a non-empty string.")
    message = message.strip()
    if len(message) > MAX_MESSAGE_LEN:
        raise ValidationError(f"'message' must be at most {MAX_MESSAGE_LEN} characters.")
    return message


def _save(session: ChatSession, user_id: int, role: str, content: str, **kw) -> ChatMessage:
    m = ChatMessage(session_id=session.id, user_id=user_id, role=role, content=content, **kw)
    db.session.add(m)
    session.last_message_at = utcnow_naive()
    db.session.commit()
    return m


def _validate_client_id(value) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= 64:
        raise ValidationError("'client_message_id' must be a string of 1-64 characters.")
    return value.strip()


def _find_retry(session: ChatSession, client_message_id: str) -> tuple[ChatMessage | None, ChatMessage | None]:
    """A message already sent with this client_message_id in this session (a retry after a network error
    or an AI failure), and the reply it got, if any. Looks at recent turns only."""
    recent = db.session.scalars(select(ChatMessage).where(ChatMessage.session_id == session.id)
                                .order_by(ChatMessage.id.desc()).limit(40)).all()
    for i, m in enumerate(recent):
        if m.role == "user" and (m.meta or {}).get("client_message_id") == client_message_id:
            later = [r for r in recent[:i] if r.role == "assistant"]
            return m, (later[-1] if later else None)
    return None, None


def _stored_reply(session: ChatSession, user_msg: ChatMessage, assistant_msg: ChatMessage) -> dict:
    meta = assistant_msg.meta or {}
    return {
        "session_id": session.id, "intent": assistant_msg.intent, "language": assistant_msg.language,
        "user_message": user_msg.to_dict(), "assistant_message": assistant_msg.to_dict(),
        "data": meta.get("data") or None, "ai_fallback_used": bool(meta.get("ai_fallback")),
        "response_source": meta.get("response_source"), "duplicate": True,
    }


def handle_message(user_id: int, message, session_id: int | None = None, action_id: int | None = None,
                   client_message_id: str | None = None) -> dict:
    """One chat turn. action_id: the proposal card a Confirm/Cancel button answers.
    client_message_id: set by the client per message and reused on retry, so a retried send never
    stores the message twice and returns the reply already given (if there was one)."""
    message = _validate_message(message)
    client_message_id = _validate_client_id(client_message_id)
    if session_id is not None:
        session = get_session(user_id, int(session_id))
    else:
        session = create_session(user_id, message[:60])
    if session.title == "New conversation":
        session.title = message[:60]

    user_msg = None
    if client_message_id:
        user_msg, answered = _find_retry(session, client_message_id)
        if user_msg and answered:
            return _stored_reply(session, user_msg, answered)

    language = detect_language(message)
    prev_context = conversation_context.previous_context(session.id)
    if user_msg is None:  # (a retry of a message whose reply failed is answered again, not stored twice)
        user_msg = _save(session, user_id, "user", message, language=language,
                         meta={"client_message_id": client_message_id} if client_message_id else None)

    result: HandlerResult | None = None
    classification = None
    memory_saved: list[dict] = []
    for hook in CONFIRMATION_HOOK:
        result = hook(user_id, session.id, message, language, prev_context=prev_context, action_id=action_id)
        if result is not None:
            classification = {"intent": "CONFIRMATION", "confidence": 1.0, "entities": {}, "source": "rule"}
            break

    if result is None:
        parts = conversation_context.split_compound(message)
        if parts:  # "tell me a joke, then what is next?" -> answer each part with its own handler
            classification, result = _handle_compound(user_id, session.id, parts, language, user_msg.id)
        else:
            classification = intent_service.classify(message)
            classification = conversation_context.apply_followup(message, classification, prev_context)
            classification["message_id"] = user_msg.id  # lets recall handlers skip the message being answered
            if classification["intent"] not in NO_EXTRACTION_INTENTS:
                from .memory_extraction import extract_and_store
                memory_saved = extract_and_store(user_id, message)
            if memory_saved and _is_memory_statement(classification["intent"], message, memory_saved):
                # "I completed my ML course" / "My goal is to become an AI engineer" / "My skills are ..." are
                # facts about the user (saved above), not a check-in, a daily-goal query or a profile question.
                classification["intent"] = "GENERAL_CHAT"
            handler = INTENT_HANDLERS.get(classification["intent"], INTENT_HANDLERS["GENERAL_CHAT"])
            result = handler(user_id, session.id, message, classification, language)

    user_msg.intent = classification["intent"]
    if memory_saved:
        _acknowledge_memory(result, classification["intent"], memory_saved)
    if classification.get("entities", {}).get("greeting") and result.fallback_reply and not result.direct_reply:
        # "hi, what is my name?" -> answer the question, keep the greeting
        from .personal_assistant_service import known_name
        name = known_name(user_id)
        result.fallback_reply = f"Hi{' ' + name if name else ''}! {result.fallback_reply}"
    ai_error = None
    used_ai = False
    if result.direct_reply:
        reply = result.direct_reply
    else:
        system = build_system_prompt(user_id, message, language, session.id, classification["intent"])
        if result.facts:
            system += ("\n\nCONTEXT – verified facts from the database (use these exactly; "
                       "include only the ones that answer the question):\n" + result.facts)
        if result.extra_instructions:
            system += "\n\nTASK: " + result.extra_instructions
        history = recent_history(session.id, exclude_id=user_msg.id)
        try:
            reply = ai_service.get_ai().chat_text(system, history + [{"role": "user", "content": message}])
            used_ai = True
        except AIServiceError as exc:
            if result.fallback_reply:
                reply, ai_error = result.fallback_reply, exc.message
            else:
                db.session.commit()  # keep the user message
                raise

    intent = classification["intent"]
    # Honest provenance of the reply (additive field; `ai_fallback_used` keeps its old meaning):
    #   ai              - phrased by the AI provider (Gemini or OpenAI)
    #   database        - built from the user's records without AI
    #   rules           - built-in assistant text (greeting, motivation, focus, help) without AI
    #   offline_limited - the question needed AI, which is unavailable (the only case for an "AI unavailable" warning)
    if used_ai:
        response_source = "ai"
    elif (intent == "GENERAL_CHAT" and not memory_saved) or (result.data or {}).get("offline_supported") is False:
        response_source = "offline_limited"
    elif intent in RULE_INTENTS:
        response_source = "rules"
    else:
        response_source = "database"

    meta = {"intent_source": classification.get("source"), "confidence": classification.get("confidence"),
            "response_source": response_source}
    if ai_error:
        meta["ai_fallback"] = True
    if classification.get("followup"):
        meta["followup"] = True
    if result.data:
        meta["data"] = result.data
    ctx = conversation_context.build_context(intent, classification, result.data)
    if ctx:
        meta["context"] = ctx
    assistant_msg = _save(session, user_id, "assistant", reply, intent=intent, language=language, meta=meta)
    return {
        "session_id": session.id,
        "intent": intent,
        "language": language,
        "user_message": user_msg.to_dict(),
        "assistant_message": assistant_msg.to_dict(),
        "data": result.data or None,
        "ai_fallback_used": bool(ai_error),
        "response_source": response_source,
    }


def _acknowledge_memory(result: HandlerResult, intent: str, saved: list[dict]) -> None:
    """Tell the model (and the offline reply) what was just stored, so the answer confirms it once."""
    lines = [f"- {m['content']}" + (" (updated)" if m["action"] == "updated" else "") for m in saved]
    result.data = {**(result.data or {}), "memory_saved": saved}
    note = "SAVED to the user's long-term Personal Memory from this message:\n" + "\n".join(lines)
    result.facts = f"{result.facts}\n\n{note}" if result.facts else note
    ack = ("Briefly confirm (one short sentence) that you have saved these details to their Personal Memory; "
           "do not list them all back. If the message also asks something, answer that too.")
    result.extra_instructions = f"{result.extra_instructions} {ack}" if result.extra_instructions else ack
    if intent == "GENERAL_CHAT":  # pure "about me" statement: the offline reply confirms the save
        result.fallback_reply = ("Thanks for sharing! I've saved this to your Personal Memory:\n"
                                 + "\n".join(f"• {m['content']}" for m in saved))
        result.data.pop("offline_supported", None)


def _handle_compound(user_id: int, session_id: int, parts: list[str], language: str,
                     message_id: int | None = None) -> tuple[dict, HandlerResult]:
    """Answer each part of a two-part message deterministically and join the answers.
    At most one data change is carried out; a second change is not applied and the user is asked to
    send it on its own (so each change gets its own confirmation)."""
    replies, datas, intents = [], [], []
    wrote = False
    for part in parts:
        cls = intent_service.apply_date_reference(part, intent_service.keyword_classify(part))
        cls["source"] = "keyword"
        cls["message_id"] = message_id
        if cls["intent"] in conversation_context.WRITE_INTENTS:
            if wrote:
                replies.append(f"I haven't done \"{part}\" yet: please send it as a separate message so I can "
                               "handle one change at a time.")
                datas.append({"intent": cls["intent"], "message": part, "data": None, "skipped": True})
                intents.append(cls["intent"])
                continue
            wrote = True
        handler = INTENT_HANDLERS.get(cls["intent"], INTENT_HANDLERS["GENERAL_CHAT"])
        r = handler(user_id, session_id, part, cls, language)
        replies.append(r.direct_reply or r.fallback_reply or r.facts or "")
        datas.append({"intent": cls["intent"], "message": part, "data": r.data or None})
        intents.append(cls["intent"])
    classification = {"intent": intents[0], "confidence": 0.8, "entities": {}, "source": "keyword",
                      "parts": intents}
    combined = HandlerResult(direct_reply="\n\n".join(x for x in replies if x),
                             data={"parts": datas, **(datas[0]["data"] or {})})
    return classification, combined

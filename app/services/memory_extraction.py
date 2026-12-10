"""Automatic long-term memory extraction from chat messages.

Called by chat_service.handle_message for every user message (before the intent handler runs, so the
same turn can already use what was just learned):

  1. gate      - only declarative first-person statements ("I am...", "I work at...", "I'm learning...");
                 questions, requests and very short messages are skipped without any AI call.
  2. extract   - AI JSON extraction (Gemini/OpenAI via ai_service) (MEMORY_AI_EXTRACTION, default on) with the user's existing memory
                 keys, so a changed fact reuses its key; deterministic rules when the AI is off/unavailable.
  3. store     - memory_service.upsert_extracted(): one ACTIVE row per (user, memory_key). A changed value
                 archives the old row (is_active=false, kept as history) and adds the new one.

Never raises: a failure here is logged and the chat answer continues without saving.
"""
import logging
import re

from flask import current_app

from ..utils.errors import AIServiceError

log = logging.getLogger(__name__)

EXTRACT_CATEGORIES = ("personal_profile", "career", "skill", "project", "learning", "goal", "preference", "decision")
CATEGORY_ALIASES = {
    "personal_profile": "personal_profile", "profile": "personal_profile", "personal": "personal_profile",
    "career": "career", "skill": "skill", "skills": "skill", "technical_skills": "skill",
    "project": "project", "projects": "project", "learning": "learning", "goal": "goal", "goals": "goal",
    "preference": "preference", "preferences": "preference", "decision": "decision",
    "important_decisions": "decision", "decisions": "decision",
}
MIN_CONFIDENCE = 0.6
MAX_ITEMS = 25
MAX_CONTENT = 500

_FIRST_PERSON = re.compile(
    r"(?i)\b(i am|i'm|im|i have|i've|i had|i was|my|i work\w*|i live|i prefer|i want|i wish|i plan\w*|i aim|"
    r"i complet\w*|i finish\w*|i join\w*|i chang\w*|i switch\w*|i mov\w*|i start\w*|i know|i use|i like|i love|"
    r"i decid\w*|i will|i'll|i got|i learn\w*|i stud\w*|please (always|never)|from now on)\b|\bnaan\b|நான்|என்")
_QUESTION_START = re.compile(
    r"(?i)^\s*(what|which|who|whom|whose|when|where|why|how|do|does|did|can|could|would|should|is|are|am|will|"
    r"tell me|show|list|give me|explain|help|suggest|recommend|write|create|generate|make)\b")


def looks_like_disclosure(message: str) -> bool:
    """True when at least one sentence is a first-person statement (not a question or request)."""
    text = (message or "").strip()
    if len(text) < 12:
        return False
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", text):
        s = sentence.strip()
        if not s or s.endswith("?") or _QUESTION_START.match(s):
            continue
        if _FIRST_PERSON.search(s):
            return True
    return False


def is_question(message: str) -> bool:
    """True when any sentence asks something or requests help ("I'm learning ML. What should I study next?")."""
    return any(s.strip().endswith("?") or _QUESTION_START.match(s)
               for s in re.split(r"(?<=[.!?])\s+|\n+", (message or "").strip()) if s.strip())


def slug(text: str, limit: int = 60) -> str:
    return re.sub(r"[^a-z0-9]+", "_", (text or "").lower()).strip("_")[:limit].strip("_")


# ---------------------------------------------------------------- deterministic rules (offline fallback)

_END = r"(?=\s*(?:[.;!\n]|$))"
_SHORT_TERM = re.compile(r"(?i)\b(today|tonight|tomorrow|this (morning|afternoon|evening|week|weekend))\b")
_PROJECT_VERB = re.compile(r"(?i)^(?:and\s+)?(?:also\s+)?(?:building|developing|creating|making)\s+")
_ARTICLE = re.compile(r"(?i)^(?:the|a|an|my|our)\s+")


def _items(text: str) -> list[str]:
    parts = re.split(r"\s*(?:,|;|&|\band\b|\bas well as\b)\s*", text)
    out = []
    for p in parts:
        p = p.strip(" .!'\"")
        if p and len(p) <= 60 and len(p.split()) <= 8 and p.lower() not in ("also", "etc"):
            out.append(p)
    return out


# "My current projects are:" / "My skills:" / "I am currently working on:" followed by a list
_LIST_HEADER = re.compile(
    r"(?i)^\s*(?:my\s+(?:current\s+|ongoing\s+|recent\s+|main\s+|key\s+|technical\s+|long[- ]term\s+|career\s+)*"
    r"(?P<noun>projects?|skills?|goals?|learning(?:\s+topics)?|courses)\s*(?:are|is|include|includes)?\s*:?"
    r"|I(?:'m| am)\s+(?:currently\s+|also\s+)?(?P<verb>working on|building|learning|studying)\s*:)\s*(?P<rest>.*)$")
_LIST_ITEM = re.compile(r"^\s*(?:\d{1,2}\s*[.)]|[-*•–])\s*(?P<item>\S.*)$")
_LIST_CATEGORY = {"project": "project", "skill": "skill", "goal": "goal", "learning": "learning", "course": "learning",
                  "working on": "project", "building": "project", "studying": "learning"}


def _list_item_memory(category: str, item: str) -> dict | None:
    item = " ".join(item.split()).strip(" .;,")
    if len(item) < 2:
        return None
    if category == "project":
        # key from the project's name, before "using Angular, Flask ..." / "for ..." details
        name = re.split(r"(?i)\s+(?:using|with|built with|for|in|on|based on)\s+|\s+[-–(]", item)[0].strip()
        name = re.sub(r"(?i)\s+project$", "", _ARTICLE.sub("", name)).strip() or item
        return {"category": "project", "key": slug(name, 50), "content": f"Current project: {item}.",
                "title": name[:80], "confidence": 0.85}
    if category == "skill":
        return {"category": "skill", "key": slug(item), "content": f"Skilled in {item}.", "title": item[:60],
                "confidence": 0.8}
    if category == "learning":
        return {"category": "learning", "key": slug(item), "content": f"Learning {item}.", "title": item[:60],
                "confidence": 0.8}
    if category == "goal" and not _SHORT_TERM.search(item):
        key = slug(re.sub(r"(?i)^(to |become |an? |the )+", "", item), 40)
        return {"category": "goal", "key": key, "content": f"Goal: {item}.", "title": item[:60], "confidence": 0.8}
    return None


def _extract_lists(message: str) -> tuple[list[dict], str]:
    """Pull "header + numbered/bulleted lines" blocks out of the message. Returns (memories, remaining text)."""
    lines = (message or "").splitlines()
    out, rest, i = [], [], 0
    while i < len(lines):
        h = _LIST_HEADER.match(lines[i])
        if h:
            word = (h.group("noun") or h.group("verb") or "").lower()
            category = _LIST_CATEGORY.get(word.rstrip("s") if h.group("noun") else word)
            if word.startswith("learning"):
                category = "learning"
            j, items = i + 1, []
            while j < len(lines) and (_LIST_ITEM.match(lines[j]) or not lines[j].strip()):
                if lines[j].strip():
                    items.append(_LIST_ITEM.match(lines[j]).group("item"))
                j += 1
            if category and items:
                out += [m for m in (_list_item_memory(category, it) for it in items) if m]
                i = j
                continue
            if category == "project" and h.group("rest") and h.group("noun"):
                # one line: "My current projects are HMIS; Personal AI Assistant" (";" or "," separated)
                sep = ";" if ";" in h.group("rest") else ","
                out += [m for m in (_list_item_memory(category, it) for it in
                                    re.split(rf"\s*{sep}\s*|\s+and\s+(?=[A-Z])", h.group("rest"))) if m]
                i += 1
                continue
        rest.append(lines[i])
        i += 1
    return out, "\n".join(rest)


def rule_extract(message: str) -> list[dict]:
    """Deterministic extraction: list blocks first, then one sentence at a time (so a value never runs
    into the next sentence)."""
    out, message = _extract_lists(message)
    seen = {(m["category"], m["key"]) for m in out}
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", message or ""):
        sentence = " ".join(sentence.split()).rstrip(" .!")
        if not sentence:
            continue
        for item in _rule_extract_sentence(sentence):
            ident = (item["category"], item["key"])
            if ident not in seen:
                seen.add(ident)
                out.append(item)
    return out[:MAX_ITEMS]


def _rule_extract_sentence(text: str) -> list[dict]:
    out: list[dict] = []

    def add(category, key, content, title, confidence=0.8):
        out.append({"category": category, "key": key, "content": content, "title": title, "confidence": confidence})

    m = (re.search(r"\b(?i:my name is) ([A-Za-z][A-Za-z.'-]+(?: [A-Z][A-Za-z.'-]+){0,2})", text)
         or re.search(r"\b(?:I am|I'm) ([A-Z][a-z][A-Za-z'-]+(?: [A-Z][a-z][A-Za-z'-]+){0,2})(?=\s*[.,!;]|\s*$|\s+and\b|\s+from\b)",
                      text))
    if m:
        name = m.group(1).strip()
        add("personal_profile", "name", name.title() if name.islower() else name, "Name", 0.9)
    m = re.search(r"\b(?:I live in|I(?:'m| am) (?:from|based in|living in)|I stay in)\s+"
                  r"([A-Z][\w]+(?:(?:,\s*|\s+)[A-Z][\w]+){0,3})", text)
    if m:
        add("personal_profile", "location", f"Lives in {m.group(1)}.", "Location")
    m = re.search(r"(?i)\b(?:I am|I'm|I work as|I am working as) (?:an? |the )?((?:[A-Za-z+#.-]+ ){0,3}"
                  r"(?:developer|engineer|designer|architect|analyst|manager|lead|consultant|scientist|student|tester|"
                  r"administrator|programmer))\b", text)
    if m:
        add("career", "role", f"Works as a {m.group(1).strip()}.", "Current role")
    m = (re.search(r"(?i)(\d+(?:\.\d+)?\+?)\s*(?:years?|yrs?)\s+of\s+([A-Za-z][\w.+#-]*(?:\s[A-Za-z][\w.+#-]*){0,2})\s+experience",
                   text)
         or re.search(r"(?i)(\d+(?:\.\d+)?\+?)\s*(?:years?|yrs?)\s+(?:of\s+)?experience"
                      r"(?:\s+(?:in|with|as)\s+([A-Za-z][\w.+#-]*(?:\s[A-Za-z][\w.+#-]*){0,2}))?", text))
    if m:
        years, field = m.group(1).replace(" ", ""), (m.group(2) or "").strip()
        add("career", "experience", f"Has {years} years of {field + ' ' if field else ''}experience.", "Experience")
    m = re.search(r"\b(?:I (?:currently )?work (?:at|for|in)|I(?:'m| am) (?:currently )?working (?:at|for|in)|"
                  r"I(?:'ve| have)? (?:recently )?joined|[Mm]y (?:current |new )?company is|"
                  r"I(?:'ve| have)? (?:changed|switched|moved) (?:my )?(?:company|job) to)\s+"
                  r"([A-Z][\w.&-]*(?:\s+[A-Z][\w.&-]*){0,5})", text)
    # "Frontend Angular Developer at OASYS Cybernetics Pvt Ltd" (company after the role)
    m = m or re.search(r"(?i:\b(?:developer|engineer|designer|architect|analyst|manager|lead|consultant|scientist|"
                       r"tester|administrator|programmer|intern))\s+(?:at|in|with)\s+([A-Z][\w.&-]*(?:\s+[A-Z][\w.&-]*){0,5})",
                       text)
    if m:
        add("career", "company", f"Works at {m.group(1).strip(' .')}.", "Company", 0.85)
    for m in re.finditer(r"(?i)\bI(?:'m| am)?\s+(?:currently\s+|also\s+|now\s+)?(?:learning|studying)\s+(.+?)" + _END, text):
        for item in _items(m.group(1)):
            add("learning", slug(item), f"Learning {item}.", item)
    for m in re.finditer(r"(?i)\bI(?:'ve| have)?\s+(?:now\s+|just\s+)?(?:completed|finished)\s+(?:my\s+|the\s+|a\s+|an\s+)?"
                         r"(.+?)\s+(course|certification|training|fundamentals|program(?:me)?|degree|bootcamp|class(?:es)?)"
                         + _END, text):
        topic = m.group(1).strip()
        add("learning", slug(topic), f"Completed the {topic} {m.group(2).lower()}.", topic, 0.85)
    for m in re.finditer(r"(?i)\b(?:my (?:long[- ]term |career |main |ultimate )?goal is (?:to )?|I want to become |"
                         r"I(?:'d| would) like to become |I aim to become |I plan to become )(.+?)" + _END, text):
        goal = m.group(1).strip()
        if _SHORT_TERM.search(goal):
            continue  # "my goal is to finish the API today" is a daily goal, not a long-term memory
        become = not re.match(r"(?i)my .*goal is", m.group(0))
        content = f"Wants to become {goal}." if become else f"Goal: {goal}."
        add("goal", slug(re.sub(r"(?i)^(to |become |an? |the )+", "", goal), 40), content, goal[:60])
    for m in re.finditer(r"(?i)\b(?:I prefer|please always|please never|from now on,?)\s+(.+?)" + _END, text):
        pref = m.group(1).strip()
        prefix = "Never: " if re.search(r"(?i)please never", m.group(0)) else "Prefers "
        add("preference", slug(pref, 40), f"{prefix}{pref}.", pref[:60])
    m = re.search(r"(?i)\bmy (?:technical |main |key )?skills (?:are|include)[:\s]+(.+?)" + _END, text)
    if m:
        for item in _items(m.group(1)):
            add("skill", slug(item), f"Skilled in {item}.", item)
    m = re.search(r"(?i)\bI(?:'m| am)?\s+(?:currently\s+|also\s+)?(?:working on|building|developing|creating)\s+(.+?)"
                  + _END, text)
    if m:  # one memory per named project: "the HMIS project and building a Personal AI Assistant, ..."
        for item in _items(m.group(1)):
            name = _ARTICLE.sub("", _ARTICLE.sub("", _PROJECT_VERB.sub("", item)).strip())
            name = re.sub(r"(?i)\s+project$", "", name).strip()
            if len(name) >= 2 and name[0].isupper():  # named things only, not "my fitness" or "it"
                add("project", slug(name, 50), f"Working on the {name} project.", name[:80])
    return out


# ---------------------------------------------------------------- AI extraction

_PROMPT = """You maintain the long-term memory of a personal AI assistant about its user.
From the user's latest message, extract ONLY durable facts the user states about THEMSELVES that will matter in future conversations:
- personal_profile: name, location, languages spoken
- career: current role/title, company, years of experience, domain, job changes
- skill: technical or professional skills (one item per skill)
- project: projects they work or worked on (one item per project)
- learning: topics/courses they are learning or have completed (one item per topic; say "Learning X" or "Completed X")
- goal: career or long-term goals
- preference: how they want the assistant to answer (language, style, level of detail, examples, things to avoid)
- decision: important decisions they have made
Do NOT extract: questions, requests for help, moods or feelings, greetings, food or entertainment likes, plans for a single day, schedule items, facts about other people, or anything hypothetical or uncertain. If nothing qualifies return {"memories": []}.
Rules:
- key: short snake_case id of the fact, WITHOUT the category (e.g. name, location, role, company, experience, or the topic: angular, machine_learning, hmis). Use one stable key per fact. If a fact updates one of the EXISTING MEMORIES below (same category), reuse its key exactly.
- content: one short third-person sentence in English with the exact details given (e.g. "Works at OASYS Cybernetics Pvt Ltd.", "Completed the Machine Learning course."). For key "name" the content is just the name.
- title: 2-6 words.
- confidence: 0..1; use >= 0.8 only for facts stated clearly.
- If the user says a fact changed without giving the new value (e.g. "I changed my company"), use the same key with content describing that ("Changed company; new company not shared yet.").
- Never invent details that are not in the message.
EXISTING MEMORIES (category:key = content):
{existing}"""

_SCHEMA = ('{"memories": [{"category": "personal_profile|career|skill|project|learning|goal|preference|decision", '
           '"key": "snake_case", "title": "string", "content": "string", "confidence": 0.0}]}')


def _existing_lines(user_id: int) -> str:
    from sqlalchemy import select

    from ..extensions import db
    from ..models import PersonalMemory

    rows = db.session.scalars(select(PersonalMemory).where(
        PersonalMemory.user_id == user_id, PersonalMemory.is_active.is_(True), PersonalMemory.memory_key.is_not(None))
        .order_by(PersonalMemory.updated_at.desc()).limit(80)).all()
    return "\n".join(f"- {m.memory_key} = {m.content[:150]}" for m in rows) or "(none yet)"


def _clean(items) -> list[dict]:
    out = []
    if not isinstance(items, list):
        return out
    for it in items[:MAX_ITEMS]:
        if not isinstance(it, dict):
            continue
        category = CATEGORY_ALIASES.get(str(it.get("category", "")).strip().lower())
        key = slug(str(it.get("key") or it.get("title") or ""))
        content = it.get("content")
        try:
            confidence = float(it.get("confidence", 0.8))
        except (TypeError, ValueError):
            continue
        if not category or not key or not isinstance(content, str) or not content.strip():
            continue
        if confidence < MIN_CONFIDENCE or confidence > 1:
            continue
        if key.startswith(category + "_"):  # "career_company" -> "company"
            key = key[len(category) + 1:] or key
        title = it.get("title") if isinstance(it.get("title"), str) and it["title"].strip() else content
        out.append({"category": category, "key": key, "content": content.strip()[:MAX_CONTENT],
                    "title": title.strip()[:120], "confidence": round(confidence, 2)})
    return out


def ai_extract(user_id: int, message: str) -> list[dict] | None:
    """None when the AI could not be used (caller falls back to rules); [] when it found nothing."""
    from . import ai_service

    ai = ai_service.get_ai()
    if not ai.is_available():
        return None
    try:
        data = ai.chat_json(_PROMPT.replace("{existing}", _existing_lines(user_id)),
                            [{"role": "user", "content": message}], schema_hint=_SCHEMA, max_tokens=900)
    except AIServiceError as exc:
        log.warning("AI memory extraction failed, using rules: %s", exc.message)
        return None
    if not isinstance(data, dict) or "memories" not in data:
        log.warning("AI memory extraction returned an unexpected shape, using rules")
        return None
    return _clean(data["memories"])


def extract_and_store(user_id: int, message: str) -> list[dict]:
    """Extract durable facts from one message and save them for this user. Returns what was created or
    updated (unchanged facts are not repeated): [{id, category, title, content, action}]."""
    cfg = current_app.config
    if not cfg.get("MEMORY_AUTO_EXTRACT", True) or not looks_like_disclosure(message):
        return []
    from ..extensions import db
    from . import memory_service

    try:
        items = ai_extract(user_id, message) if cfg.get("MEMORY_AI_EXTRACTION", True) else None
        method = "ai"
        if not items:  # AI unavailable/failed (None) or found nothing ([]): the rules may still find facts
            rules = _clean(rule_extract(message))
            if rules or items is None:
                items, method = rules, "rules"
        saved = []
        for it in items:
            mem, action = memory_service.upsert_extracted(user_id, it["category"], it["key"], it["content"],
                                                          it["title"], it["confidence"])
            if mem is not None and action in ("created", "updated"):
                saved.append({"id": mem.id, "category": mem.category, "title": mem.title, "content": mem.content,
                              "memory_key": mem.memory_key, "action": action})
        if items:
            log.info("Memory extraction (%s) for user %s: %d fact(s), %d saved/updated",
                     method, user_id, len(items), len(saved))
        return saved
    except Exception:  # memory must never break the chat answer
        db.session.rollback()
        log.exception("Memory extraction failed for user %s", user_id)
        return []

"""Deterministic personal-assistant skills that work WITHOUT OpenAI.

Each handler reads only the data its own question needs (strict context policy) through the existing services and
returns a complete `fallback_reply`. When OpenAI is available, chat_service may let the model phrase the facts;
otherwise the fallback reply is sent as-is. Nothing here invents personal data, and nothing here adds unrelated
information (no schedule in a motivation answer, no memories in a name answer).

Intents: GREETING, SMALL_TALK, PROFILE_QUERY, FOCUS_HELP, MOTIVATION, LEARNING_PROGRESS, APP_HELP,
GENERAL_CHAT (offline reply).
"""
import re
import zlib
from datetime import timedelta

from flask import current_app

from ..extensions import db
from ..models import User
from ..utils.datetime_utils import now_local, today_local
from ..utils.validators import parse_date
from . import activity_service, memory_service, schedule_service
from .chat_service import HandlerResult, register_intent
from .intent_service import NAME_QUESTION

LEARNING_WORDS = re.compile(r"(?i)\b(learn\w*|stud\w*|course|tutorial|practi[cs]e\w*|python|ai\b|reading|lesson|class)")


# ---------------------------------------------------------------- shared helpers

def known_name(user_id: int) -> str | None:
    """The user's name: profile full_name, else the name they told the assistant in chat, else the account
    name; None if it was never provided."""
    profile = memory_service.get_profile(user_id)
    if profile.full_name:
        return profile.full_name
    chat_name = memory_service.memory_name(user_id)
    if chat_name:
        return chat_name
    user = db.session.get(User, user_id)
    if user and user.name and user.name != "Default User":  # auto-created placeholder is not a real name
        return user.name
    return None


def _pick(options: list[str], key: str) -> str:
    """Stable variety: the same message gets the same answer, different messages rotate."""
    return options[zlib.crc32(key.encode()) % len(options)]


def _t(t) -> str:
    return t.strftime("%I:%M %p").lstrip("0")


def _fmt_minutes(m: int) -> str:
    h, mm = divmod(int(m), 60)
    return f"{h}h {mm}m" if h else f"{mm}m"


# ---------------------------------------------------------------- greeting & small talk

@register_intent("GREETING")
def _greeting(user_id, session_id, message, cls, language):
    name = known_name(user_id)  # the name is appropriate in a greeting; schedule/memories are not
    hello = {"ta": "வணக்கம்", "tanglish": "Vanakkam"}.get(language, "Hi")
    reply = f"{hello}{' ' + name if name else ''}! How can I help you today?"
    return HandlerResult(facts=reply, fallback_reply=reply,
                         extra_instructions="Greet the user warmly in one short sentence. Do not mention their schedule.")


_JOKES = [
    "Why do programmers prefer dark mode? Because light attracts bugs!",
    "I told my computer I needed a break, and it said: \"No problem, I'll go to sleep.\"",
    "Why did the developer go broke? Because he used up all his cache.",
    "My to-do list and I have an understanding: I write it, it waits patiently.",
]
_FACTS = [
    "Fun fact: the Pomodoro technique is named after a tomato-shaped kitchen timer.",
    "Fun fact: honey never spoils — edible honey has been found in ancient Egyptian tombs.",
    "Fun fact: a short walk after lunch can noticeably improve afternoon focus.",
    "Fun fact: octopuses have three hearts and blue blood.",
]
CAPABILITIES = (
    "• Your schedule: \"dec 7 plan\", \"tomorrow afternoon plan\", \"what's next?\", \"when am I free today?\"\n"
    "• Changes: \"add gym tomorrow at 6 PM\", \"move lunch to 1:30 PM\", \"I completed Learn AI\"\n"
    "• Tracking & goals: \"what did I complete today?\", \"did I miss any check-ins?\", \"what are my goals today?\"\n"
    "• Insights: \"how productive was I today?\", \"show my learning progress\", \"where am I wasting time?\"\n"
    "• You: \"what is my name?\", \"what do you remember about me?\", \"remember that ...\"\n"
    "• Support: \"motivate me\", \"help me focus\", \"how does the Activity Tracker work?\""
)


def _day_status(user_id: int) -> str:
    from . import productivity_service
    d = today_local()
    items = schedule_service.items_for_date(user_id, d)
    m = productivity_service.compute_daily(user_id, d)
    parts = [f"So far today you've tracked {_fmt_minutes(m['tracked_minutes'])}" if m["tracked_minutes"]
             else "You haven't recorded any check-ins yet today"]
    if items:
        done = sum(1 for i in items if i.status == "completed")
        parts.append(f"{done} of {len(items)} planned activities are marked completed")
    else:
        parts.append("there's nothing scheduled for today")
    return ", and ".join(parts) + "."


@register_intent("SMALL_TALK")
def _small_talk(user_id, session_id, message, cls, language):
    q = message.lower()
    data = {}
    if re.search(r"how (is|was) my day|how'?s my day", q):
        reply = _day_status(user_id)  # the user explicitly asked about their day
        data["day_status"] = True
    elif re.search(r"joke|funny|laugh|smile", q):
        reply = _pick(_JOKES, message)
    elif re.search(r"interesting|fun fact", q):
        reply = _pick(_FACTS, message)
    elif re.search(r"what can you do|what do you do|who are you|what are you|help me\??$", q):
        reply = "I'm your Personal AI assistant. Here's what I can do:\n" + CAPABILITIES
    elif re.search(r"thank", q):
        reply = "You're welcome! Happy to help."
    elif re.search(r"\bbye\b|good night", q):
        reply = "Goodbye! Have a good rest — see you soon."
    elif re.search(r"let'?s (talk|chat)|talk to me", q):
        reply = "Sure! What's on your mind? You can also ask me about your plans, progress or goals."
    else:  # how are you / what's up / eppadi irukka
        reply = {"tanglish": "Naan nalla irukken, thanks for asking! Ungalukku epdi pogudhu?",
                 "ta": "நான் நன்றாக இருக்கிறேன், கேட்டதற்கு நன்றி! உங்கள் நாள் எப்படி போகிறது?"}.get(
            language, "I'm doing well, thanks for asking! How is your day going?")
    if data.get("day_status"):  # real numbers from the database: the AI must use them as given
        return HandlerResult(facts=reply, fallback_reply=reply, data=data,
                             extra_instructions="Tell the user how their day is going, briefly and warmly.")
    # Casual chat: the template is only an offline fallback / example, so the AI answers what was
    # actually asked (a joke about cats, a fact about space) instead of repeating a fixed line.
    return HandlerResult(fallback_reply=reply, data=data,
                         extra_instructions="Reply naturally and briefly to exactly what the user said (if they ask "
                                            "for a joke or fact on a topic, use that topic). Do not mention their "
                                            "schedule, tasks or productivity. Example of a suitable reply: " + reply)


# ---------------------------------------------------------------- profile

def _profile_facts(user_id: int) -> dict:
    """Profile fields + long-term memories (PostgreSQL), grouped the way the profile answers use them."""
    p = memory_service.get_profile(user_id)
    mem = memory_service.memories_by_category(user_id)

    def contents(cat, skip_key=None):
        return [m.content for m in mem.get(cat, []) if m.memory_key != skip_key]

    skills = list(p.skills or [])
    skills += [m.title if m.memory_key else m.content for m in mem.get("skill", [])
               if (m.title if m.memory_key else m.content) not in skills]
    return {"name": known_name(user_id), "occupation": p.occupation, "career_summary": p.career_summary,
            "bio": p.bio, "skills": skills, "interests": p.interests or [],
            "personal_goals": p.personal_goals or [], "learning_interests": p.learning_interests or [],
            "career_memories": contents("career"),
            "about_memories": contents("personal_profile", skip_key="personal_profile:name"),
            "project_memories": contents("project"), "learning_memories": contents("learning"),
            "goal_memories": contents("goal"), "decision_memories": contents("decision")}


_MISSING_NAME = ("I don't know your name yet. You can add it in your profile (Personal Memory → Profile) "
                 "and I'll remember it.")


@register_intent("PROFILE_QUERY")
def _profile(user_id, session_id, message, cls, language):
    f = _profile_facts(user_id)
    q = message.lower()
    asks_name = bool(NAME_QUESTION.search(q))
    asks_identity = bool(re.search(r"\bwho (am i|i am)\b|\bnaa?n\s+yaar|நான்\s*யார்", q))
    asks_job = bool(re.search(r"profession|job|occupation|role|career|designation|what do i do|work as", q))
    asks_skills = bool(re.search(r"skill", q))
    asks_interests = bool(re.search(r"interest", q))
    asks_projects = bool(re.search(r"\bprojects?\b", q))
    overview = bool(memory_service.OVERVIEW_RE.search(q)) and not asks_identity

    if asks_identity:  # "who am I?" -> identity (name + role/company), no skills/goals/schedule
        if f["name"]:
            reply = " ".join([f"You are {f['name']}."] + f["career_memories"][:2])
        else:
            reply = _MISSING_NAME
    elif asks_projects:
        items = f["project_memories"]
        reply = ("Your projects:\n" + "\n".join(f"• {x}" for x in items) if items else
                 "I don't have any of your projects saved yet. Tell me about them and I'll remember.")
    elif asks_name:
        reply = f"Your name is {f['name']}." if f["name"] else _MISSING_NAME
    elif asks_job:
        if f["occupation"] or f["career_summary"] or f["career_memories"]:
            parts = [f"Your current profession is {f['occupation']}."] if f["occupation"] else []
            if f["career_summary"]:
                parts.append(f["career_summary"])
            parts += f["career_memories"]
            reply = " ".join(parts)
        else:
            reply = ("I don't have your profession saved yet. You can add it in your profile "
                     "(Personal Memory → Profile).")
    elif asks_skills:
        reply = (f"Your saved skills: {', '.join(f['skills'])}." if f["skills"]
                 else "You haven't saved any skills yet. You can add them in your profile.")
    elif asks_interests:
        reply = (f"Your saved interests: {', '.join(f['interests'])}." if f["interests"]
                 else "You haven't saved any interests yet. You can add them in your profile.")
    else:  # tell me about myself / my profile / enna pathi sollu
        lines = []
        if f["name"]:
            lines.append(f"You are {f['name']}.")
        if f["occupation"]:
            lines.append(f"Profession: {f['occupation']}.")
        if f["career_summary"]:
            lines.append(f"Career: {f['career_summary']}")
        if f["bio"]:
            lines.append(f"About you: {f['bio']}")
        lines += f["about_memories"] + f["career_memories"]
        for label, key in (("Skills", "skills"), ("Interests", "interests"), ("Goals", "personal_goals"),
                           ("Learning interests", "learning_interests")):
            if f[key]:
                lines.append(f"{label}: {', '.join(f[key])}.")
        for label, key in (("Projects", "project_memories"), ("Learning", "learning_memories"),
                           ("Goals", "goal_memories"), ("Decisions", "decision_memories")):
            if f[key]:
                lines.append(f"{label}: " + " ".join(f[key]))
        reply = "\n".join(lines) if lines else (
            "I don't have any profile details about you yet. Fill in your profile (Personal Memory → Profile) "
            "or tell me \"remember that ...\" and I'll use it in future answers.")
    extra = ("Describe the user to themselves in a warm, natural paragraph using ONLY these facts "
             "(you may group them; do not invent anything)." if overview else None)
    return HandlerResult(facts="User profile data from their saved profile and Personal Memory (use only this; "
                               "say honestly what is missing):\n" + reply,
                         fallback_reply=reply, data={"profile": f}, extra_instructions=extra)


# ---------------------------------------------------------------- motivation & focus (no schedule injection)

_MOTIVATION = {
    "en": [
        "Every small step counts. Focus on today's work. You don't need to finish everything at once!",
        "Progress, not perfection. Start with one small task and let the momentum carry you.",
        "You've handled hard days before. Pick one task, give it 25 focused minutes, and see how far you get.",
        "Discipline beats motivation. Show up for the next hour — that's all today asks of you.",
    ],
    "tired": [
        "Feeling tired is a signal, not a failure. Take a short break, drink some water, stretch for two minutes — "
        "then start with the smallest task on your list.",
        "Low energy days still count. Do one easy, useful thing first; small wins bring the energy back.",
    ],
    "tanglish": [
        "Every small step counts! Inniki work-la focus pannunga. Ellathayum orey time-la mudikka vendam!",
        "Konjam konjama pannalam. Oru chinna task-la start pannunga — momentum thaana varum!",
    ],
    "ta": [
        "ஒவ்வொரு சிறிய அடியும் முக்கியம். இன்றைய வேலையில் கவனம் செலுத்துங்கள். எல்லாவற்றையும் ஒரே நேரத்தில் முடிக்க வேண்டியதில்லை!",
        "சிறிய பணியுடன் தொடங்குங்கள் — முன்னேற்றம் தானாக வரும்!",
    ],
}


@register_intent("MOTIVATION")
def _motivation(user_id, session_id, message, cls, language):
    tired = re.search(r"tired|exhausted|low|down|sad|drained|burnt|don'?t feel like|sorva", message.lower())
    pool = _MOTIVATION.get(language) if language in ("ta", "tanglish") else (
        _MOTIVATION["tired"] if tired else _MOTIVATION["en"])
    reply = _pick(pool, message)
    return HandlerResult(fallback_reply=reply,
                         extra_instructions="Respond to what the user actually said with warm, practical "
                                            "encouragement in 2-4 sentences (address their specific feeling or "
                                            "situation). Do NOT mention their schedule or tasks unless the user "
                                            "asked. Example of the tone: " + reply)


@register_intent("FOCUS_HELP")
def _focus(user_id, session_id, message, cls, language):
    q = message.lower()
    timer = bool(re.search(r"start (a )?\d+.?min|start (a )?focus|start (a )?timer|start (a )?pomodoro", q))
    if timer:
        reply = ("I can't start a timer from the chat — there's no focus-timer feature in the app yet. "
                 "Set a 25-minute timer on your phone or computer, then:\n"
                 "1. Pick one task and close everything else.\n2. Put your phone face down, on Do Not Disturb.\n"
                 "3. Work until the timer rings, then take a 5-minute break.")
    elif re.search(r"phone", q):
        reply = ("Phone pulling you away? Try this:\n1. Put it in another room or out of reach.\n"
                 "2. Turn on Do Not Disturb / Focus mode.\n3. Allow yourself a 2-minute phone check only in breaks.\n"
                 "4. Work in 25-minute blocks with a 5-minute break after each.")
    elif re.search(r"challenge", q):
        reply = ("Focus challenge: pick one task and work on it for 25 minutes without switching tabs or touching "
                 "your phone. Write down any distracting thought on paper and return to it later. Then take a "
                 "5-minute break — and try a second round!")
    else:
        reply = ("Let's get focused:\n1. Select one task.\n2. Keep your phone away (or on Do Not Disturb).\n"
                 "3. Work for 25 minutes without switching tasks.\n"
                 "4. Take a 5-minute break, then repeat. After four rounds, take a longer 15–30 minute break.")
    if timer:  # a real product limitation: state it exactly
        return HandlerResult(facts=reply, fallback_reply=reply,
                             extra_instructions="Explain this concisely. Never claim a timer was started.")
    return HandlerResult(fallback_reply=reply,
                         extra_instructions="Give practical, specific advice for the user's actual focus, "
                                            "concentration or productivity question in a few short points. Do not "
                                            "mention their schedule unless they asked. Never claim a timer was "
                                            "started. A generic example you may adapt: " + reply)


# ---------------------------------------------------------------- learning

def _learning_items(user_id: int, start, end, only_completed=False):
    items = schedule_service.items_in_range(user_id, start, end)
    out = [i for i in items if LEARNING_WORDS.search(i.activity)
           or activity_service.keyword_classify(i.activity)[0] == "learning"]
    return [i for i in out if i.status == "completed"] if only_completed else out


@register_intent("LEARNING_PROGRESS")
def _learning(user_id, session_id, message, cls, language):
    q = message.lower()
    today = today_local()
    ent = cls.get("entities", {})
    explicit = parse_date(ent["date"]) if ent.get("date") else None
    profile = memory_service.get_profile(user_id)
    interests = profile.learning_interests or []

    if re.search(r"what (did|have) i (learn|learnt|learned|study|studied)", q):
        d = explicit or today - timedelta(days=1)
        rows = [r for r in activity_service.activities_for_date(user_id, d) if r.category == "learning"]
        label = "yesterday" if d == today - timedelta(days=1) else ("today" if d == today else f"{d:%A, %d %b %Y}")
        if not rows:
            reply = (f"I have no learning check-ins recorded for {label}, so I can't tell what you learned. "
                     "Hourly check-ins are how learning time gets recorded.")
        else:
            lines = [f"{r.start_time:%I:%M %p} – {r.end_time:%I:%M %p}: {r.user_response or r.ai_description or 'learning'}"
                     for r in rows]
            reply = f"What you recorded as learning {label}:\n" + "\n".join(lines) + f"\n\nTotal: {len(rows)} hour(s)."
        return HandlerResult(facts=reply, fallback_reply=reply,
                             data={"date": d.isoformat(), "learning_logs": [r.to_dict() for r in rows]})

    if re.search(r"topics?.*\b(completed|covered|learnt|learned)\b|completed .*topics?", q):
        items = _learning_items(user_id, today - timedelta(days=60), today, only_completed=True)
        if items:
            reply = "Learning sessions you've marked completed:\n" + "\n".join(
                f"• {i.schedule_date:%d %b}: {i.activity}" for i in items)
        else:
            reply = ("No learning sessions are marked completed yet, so I can't list completed topics. "
                     "Say \"I completed <activity>\" after a session to record it.")
        return HandlerResult(facts=reply, fallback_reply=reply,
                             data={"completed_learning": [i.to_dict(False) for i in items]})

    if re.search(r"progress|status|summary|history|how much|time|hours|report", q):
        start = today - timedelta(days=6)
        rows, _ = activity_service.activities_in_range(user_id, start, today, "learning")
        if not rows:
            reply = ("No learning time has been recorded in the last 7 days, so there is no progress to show yet. "
                     "When you check in a learning hour, I'll track it here.")
            return HandlerResult(facts=reply, fallback_reply=reply, data={"learning_minutes": 0})
        per_day: dict = {}
        for r in rows:
            mins = (r.end_time.hour * 60 + r.end_time.minute) - (r.start_time.hour * 60 + r.start_time.minute)
            per_day[r.activity_date] = per_day.get(r.activity_date, 0) + mins
        total = sum(per_day.values())
        lines = [f"{d:%a %d %b}: {_fmt_minutes(m)}" for d, m in sorted(per_day.items())]
        reply = (f"Learning in the last 7 days ({start:%d %b} – {today:%d %b}): {_fmt_minutes(total)} on "
                 f"{len(per_day)} day(s).\n" + "\n".join(lines))
        return HandlerResult(facts="MEASURED learning time:\n" + reply, fallback_reply=reply,
                             data={"learning_minutes": total, "per_day": {d.isoformat(): m for d, m in per_day.items()}})

    if re.search(r"study plan|plan (for|my) (study|studies|learning)", q):
        from .assistant_service import free_slots
        d = explicit or today
        start_h, end_h = current_app.config["TRACKING_START_HOUR"], current_app.config["TRACKING_END_HOUR"]
        from datetime import time as _time
        gaps, _ = free_slots(user_id, d, _time(start_h), _time(end_h))
        lines = ["Suggested study plan (a suggestion based on your saved interests and free time — not recorded data):"]
        topics = interests or ["your current learning goal"]
        for (a, b), topic in zip(gaps[:3], topics * 3):
            lines.append(f"• {_t(a)} – {_t(b)}: {topic}")
        if len(lines) == 1:
            lines.append("Your day has no free slots between "
                         f"{start_h:02d}:00 and {end_h:02d}:00; try a short 25-minute session after your last activity.")
        if not interests:
            lines.append("Add learning interests in your profile so I can suggest specific topics.")
        reply = "\n".join(lines)
        return HandlerResult(facts=reply, fallback_reply=reply, data={"suggestion": True, "date": d.isoformat()})

    # what am I learning / what should I learn (today / next / on a date)
    d = explicit or today
    planned = [i for i in schedule_service.items_for_date(user_id, d)
               if LEARNING_WORDS.search(i.activity) or activity_service.keyword_classify(i.activity)[0] == "learning"]
    mem = [m["content"] for m in memory_service.list_memories(user_id, "learning")][:15]
    label = "today" if d == today else f"on {d:%A, %d %b %Y}"
    lines = []
    if planned:
        lines.append(f"Your schedule has these learning sessions {label}:")
        lines += [f"• {_t(i.start_time)} – {_t(i.end_time)}: {i.activity}" for i in planned]
    if interests:
        lines.append(f"Your learning interests: {', '.join(interests)}.")
    if mem:
        lines.append("From your Personal Memory:\n" + "\n".join(f"• {x}" for x in mem))
    reply = "\n".join(lines) if lines else (
        f"There are no learning sessions in your schedule {label}, and you haven't saved any learning interests. "
        "Add learning interests to your profile and I can suggest what to study.")
    return HandlerResult(facts=reply, fallback_reply=reply,
                         data={"date": d.isoformat(), "planned_learning": [i.to_dict(False) for i in planned],
                               "learning_interests": interests})


# ---------------------------------------------------------------- application help (describes real features only)

APP_HELP_TOPICS = [
    (r"activity tracker|check-?in", "Activity Tracker",
     "The Activity Tracker records what you actually did each hour between 9 AM and 9 PM. At 9 AM you set today's "
     "goals; every hour you get a check-in prompt and describe the previous hour. Each check-in is classified "
     "(Productive Work, Learning, Distraction, Break, Personal, Unclassified). Hours you weren't asked about stay "
     "unknown; prompted hours left unanswered become Missed Check-ins (never counted as wasted time). You can "
     "correct any entry. Open it from the sidebar: Activity Tracker."),
    (r"productivity", "Productivity",
     "Productivity analyses your check-ins against your plan: time per category, missed check-ins, completed vs "
     "incomplete planned tasks, schedule adherence and trends (daily, weekly, monthly). Measured numbers are shown "
     "separately from suggestions. Open it from the sidebar: Productivity."),
    (r"personal memory|memory|profile", "Personal Memory",
     "Personal Memory stores your profile and long-term facts about you: your background, career, skills, "
     "projects, learning, goals and preferences. When you tell me something important about yourself in chat, "
     "I save it there automatically (questions and casual chat are not saved), and you can also add facts "
     "yourself or say \"remember that ...\". You can view, search, edit or delete any memory. Open it from "
     "the sidebar: Personal Memory."),
    (r"schedule assistant", "Schedule Assistant",
     "The Schedule Assistant answers questions about your plan — what's now, what's next, today's or tomorrow's "
     "plan — and can change entries for you after you confirm. Open it from the sidebar: Schedule Assistant."),
    (r"upload|import|excel|file|my schedule", "My Schedule",
     "To upload a schedule, open My Schedule and choose a PDF, Excel (.xlsx), CSV or Word (.docx) file (max 10 MB). "
     "You'll see a preview of the extracted activities; review it and click Approve to save. Uploading the same "
     "file twice is detected as a duplicate."),
    (r"settings|language|theme", "Settings",
     "Settings is in the sidebar. There you can change your preferences such as language and appearance."),
    (r"dashboard", "Dashboard",
     "The Dashboard gives a quick overview of your day — your schedule, check-ins and progress. It's the first "
     "item in the sidebar."),
]


@register_intent("APP_HELP")
def _app_help(user_id, session_id, message, cls, language):
    q = message.lower()
    for pattern, title, text in APP_HELP_TOPICS:
        if re.search(pattern, q):
            return HandlerResult(facts=text, fallback_reply=text, data={"help_topic": title})
    reply = "Here's what I can help you with:\n" + CAPABILITIES
    return HandlerResult(facts=reply, fallback_reply=reply, data={"help_topic": "overview"})


# ---------------------------------------------------------------- general question (offline-aware)

OFFLINE_CAPABILITIES = CAPABILITIES


@register_intent("GENERAL_CHAT")
def _general(user_id, session_id, message, cls, language):
    reply = ("I can't answer that one right now — AI-generated answers are temporarily unavailable. "
             "I can still help with these using your own data:\n" + OFFLINE_CAPABILITIES)
    return HandlerResult(fallback_reply=reply, data={"offline_supported": False})

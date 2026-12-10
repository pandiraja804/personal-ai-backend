"""Deterministic date extraction from chat messages (English, Tanglish, Tamil).

Works without OpenAI. Returns explicit information instead of guessing:
  {"kind": "date",  "date": date, "text": "..."}                 single day
  {"kind": "range", "start": date, "end": date, "text": "..."}    e.g. "Dec 7-13", "this week"
  {"kind": "error", "text": "...", "reason": "..."}               a date was written but is invalid
  None                                                           no date mentioned
Numeric dates are DAY-FIRST (07-12-2026 = 7 December), matching Indian usage.
Dates are pure calendar dates (datetime.date): no timezone conversion can shift them.
"""
import re
from datetime import date, time, timedelta

MONTHS = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3, "apr": 4, "april": 4, "may": 5,
    "jun": 6, "june": 6, "jul": 7, "july": 7, "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
    # Tamil
    "ஜனவரி": 1, "பிப்ரவரி": 2, "மார்ச்": 3, "ஏப்ரல்": 4, "மே": 5, "ஜூன்": 6, "ஜூலை": 7, "ஆகஸ்ட்": 8,
    "செப்டம்பர்": 9, "அக்டோபர்": 10, "நவம்பர்": 11, "டிசம்பர்": 12,
}
WEEKDAYS = {
    "monday": 0, "mon": 0, "tuesday": 1, "tue": 1, "tues": 1, "wednesday": 2, "wed": 2, "thursday": 3, "thu": 3,
    "thur": 3, "thurs": 3, "friday": 4, "fri": 4, "saturday": 5, "sat": 5, "sunday": 6, "sun": 6,
    # Tanglish / Tamil
    "thingal": 0, "thinkal": 0, "sevvai": 1, "budhan": 2, "puthan": 2, "vyazhan": 3, "viyazhan": 3,
    "velli": 4, "sani": 5, "gnayiru": 6, "nyayiru": 6,
    "திங்கள்": 0, "செவ்வாய்": 1, "புதன்": 2, "வியாழன்": 3, "வெள்ளி": 4, "சனி": 5, "ஞாயிறு": 6,
}
RELATIVE = [  # longest phrases first
    (r"day after tomorrow|naalanniku|nalanniku|நாளை மறுநாள்", 2),
    (r"tomorrow|tmrw|tmr|naalaiku|nalaiku|naalaikku|naalai|நாளை", 1),
    (r"yesterday|nethu|neththu|netru|நேற்று", -1),
    (r"today|tonight|inniki|innaiku|indraiku|inniku|இன்று|இன்னைக்கு", 0),
]

_MONTH_RE = "|".join(sorted((re.escape(m) for m in MONTHS), key=len, reverse=True))
_WD_RE = "|".join(sorted((re.escape(w) for w in WEEKDAYS), key=len, reverse=True))
_ORD = r"(?:st|nd|rd|th)?"
_DASH = r"\s*(?:-|–|—|to|till|until)\s*"

# Patterns return (kind, groups). Order matters: ranges before single dates, full before partial.
_PATTERNS = [
    # Dec 7-13 [2026] / December 7 to 13, 2026
    # (the 2nd number must not be a clock time: "dec 7 to 8 PM" is a date + time, not Dec 7-8)
    ("range_md", re.compile(rf"\b({_MONTH_RE})\.?\s+(\d{{1,2}}){_ORD}{_DASH}(\d{{1,2}}){_ORD}(?!\s*(?:[ap]\.?m\b|[:.]\d))"
                            rf"(?:,?\s+(\d{{4}}))?\b", re.I)),
    # 7-13 Dec [2026] / 7 to 13 December
    ("range_dm", re.compile(rf"\b(\d{{1,2}}){_ORD}{_DASH}(\d{{1,2}}){_ORD}\s+({_MONTH_RE})\.?(?:,?\s+(\d{{4}}))?\b", re.I)),
    # 2026-12-07
    ("iso", re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b")),
    # 07-12-2026 / 07/12/2026 / 07.12.2026 (day-first)
    ("dmy", re.compile(r"\b(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})\b")),
    # Dec 07 2026 / December 7, 2026 / Dec 7th
    ("md", re.compile(rf"\b({_MONTH_RE})\.?\s+(\d{{1,2}}){_ORD}\b(?:,?\s+(\d{{4}})\b)?", re.I)),
    # 07 Dec 2026 / 7th of December / 7 டிசம்பர்
    ("dm", re.compile(rf"(?<!\d)(\d{{1,2}}){_ORD}\s+(?:of\s+)?({_MONTH_RE})(?:\.|\b|(?=\s|$|[,?!]))(?:,?\s+(\d{{4}})\b)?", re.I)),
]


def _infer_year(month: int, day: int, today: date) -> int:
    """No year given: use this year, unless that date is more than ~6 months in the past."""
    try:
        candidate = date(today.year, month, day)
    except ValueError:
        return today.year
    return today.year + 1 if candidate < today - timedelta(days=183) else today.year


def _make(y, m, d):
    try:
        return date(int(y), int(m), int(d))
    except (TypeError, ValueError):
        return None


def extract_date_reference(text: str, today: date) -> dict | None:
    if not text:
        return None
    t = text.strip()

    for kind, pat in _PATTERNS:
        m = pat.search(t)
        if not m:
            continue
        g = m.groups()
        span = m.group(0)
        if kind in ("range_md", "range_dm"):
            mon, d1, d2, yr = (g[0], g[1], g[2], g[3]) if kind == "range_md" else (g[2], g[0], g[1], g[3])
            month = MONTHS[mon.lower().rstrip(".")]
            year = int(yr) if yr else _infer_year(month, int(d1), today)
            start, end = _make(year, month, d1), _make(year, month, d2)
            if not start or not end or end < start:
                return {"kind": "error", "text": span, "reason": f"'{span}' is not a valid date range."}
            return {"kind": "range", "start": start, "end": end, "text": span}
        if kind == "iso":
            dt = _make(g[0], g[1], g[2])
        elif kind == "dmy":
            dt = _make(g[2], g[1], g[0])
        elif kind == "md":
            month = MONTHS[g[0].lower().rstrip(".")]
            dt = _make(g[2] or _infer_year(month, int(g[1]), today), month, g[1])
        else:  # dm
            month = MONTHS[g[1].lower().rstrip(".")]
            dt = _make(g[2] or _infer_year(month, int(g[0]), today), month, g[0])
        if dt is None:
            return {"kind": "error", "text": span, "reason": f"'{span}' is not a valid calendar date."}
        return {"kind": "date", "date": dt, "text": span}

    low = t.lower()
    if re.search(r"\b(this week|current week|indha vaaram|intha vaaram|இந்த வாரம்)\b", low):
        start = today - timedelta(days=today.weekday())
        return {"kind": "range", "start": start, "end": start + timedelta(days=6), "text": "this week"}
    if re.search(r"\b(next week|adutha vaaram|அடுத்த வாரம்)\b", low):
        start = today - timedelta(days=today.weekday()) + timedelta(days=7)
        return {"kind": "range", "start": start, "end": start + timedelta(days=6), "text": "next week"}

    for pattern, offset in RELATIVE:
        m = re.search(rf"(?<!\w)({pattern})(?!\w)", low)
        if m:
            return {"kind": "date", "date": today + timedelta(days=offset), "text": m.group(1), "relative": True}

    m = re.search(rf"(?<!\w)(next\s+|this\s+|coming\s+|on\s+)?({_WD_RE})(?!\w)", low)
    # 3-letter abbreviations ("sat", "sun", "wed") are ordinary words too: require a prefix for them.
    while m and len(m.group(2)) <= 4 and m.group(2).isascii() and not m.group(1):
        m = re.compile(rf"(?<!\w)(next\s+|this\s+|coming\s+|on\s+)?({_WD_RE})(?!\w)").search(low, m.end())
    if m:
        target = WEEKDAYS[m.group(2)]
        delta = (target - today.weekday()) % 7
        if (m.group(1) or "").strip() == "next" and delta == 0:
            delta = 7
        return {"kind": "date", "date": today + timedelta(days=delta), "text": m.group(0).strip(),
                "weekday_assumed": True}
    return None


def strip_dates(text: str) -> str:
    """Remove explicit date expressions so numbers inside them are not mistaken for times."""
    out = text
    for _kind, pat in _PATTERNS:
        out = pat.sub(" ", out)
    return out


def long_label(d: date) -> str:
    """'Monday, December 7, 2026'"""
    return f"{d:%A}, {d:%B} {d.day}, {d.year}"


# ---------------------------------------------------------------- period of day / time window

# name -> (start, end). Night wraps midnight (end < start).
PERIODS = {
    "morning": (time(5, 0), time(12, 0)),
    "afternoon": (time(12, 0), time(17, 0)),
    "evening": (time(17, 0), time(21, 0)),
    "night": (time(21, 0), time(5, 0)),
}
_PERIOD_WORDS = [  # (regex, period). English, Tanglish, Tamil.
    (r"mornings?|kaalai|kalaila|kaalaila|காலை", "morning"),
    (r"afternoons?|noon|madhiyam|mathiyam|madhyanam|மதியம்", "afternoon"),
    (r"evenings?|saayangalam|sayangalam|saayankaalam|maalai|சாயங்காலம்|மாலை", "evening"),
    (r"night|nights|nite|raathiri|rathiri|iravu|இரவு|ராத்திரி", "night"),
]
_T = r"\d{1,2}(?:[:.]\d{2})?\s*(?:a\.?m\.?|p\.?m\.?)?"
_TIME_RANGE = [
    re.compile(rf"\b(?:between|from)\s+({_T})\s*(?:and|to|till|until|-|–|—)\s*({_T})", re.I),
    re.compile(rf"(?<![\d:.])({_T})\s*(?:-|–|—|to|till|until)\s*({_T})(?![\d:])", re.I),
]


def _to_time(s: str) -> time | None:
    m = re.fullmatch(r"(\d{1,2})(?:[:.](\d{2}))?\s*(a\.?m\.?|p\.?m\.?)?", s.strip(), re.I)
    if not m:
        return None
    h, mi, mer = int(m.group(1)), int(m.group(2) or 0), (m.group(3) or "").lower().replace(".", "")
    if mer == "pm" and h < 12:
        h += 12
    elif mer == "am" and h == 12:
        h = 0
    if h > 23 or mi > 59:
        return None
    return time(h, mi)


def _has_meridiem(s: str) -> bool:
    return bool(re.search(r"[ap]\.?m\.?", s, re.I))


def _fmt12(t: time) -> str:
    return t.strftime("%I:%M %p")


_SINGLE_TIME = re.compile(r"(?:\b(from|to|at|till|until|by|->)\s+)?(?<![\d:.])(\d{1,2}(?::\d{2}|\.\d{2})?\s*(?:a\.?m\.?|p\.?m\.?)|\d{1,2}:\d{2})(?:\s*(ku|kku))?(?![\d])", re.I)


def extract_times(text: str) -> list[dict]:
    """All explicit clock times in a message, in order: [{"time", "prefix", "text"}].
    Only unambiguous forms count (with AM/PM or HH:MM). Dates are stripped first so "07.12.2026" is not 07:12.
    `prefix` is the preposition before the time (from/to/at/...), or "ku" for Tanglish "1:30 PM ku"."""
    out = []
    for m in _SINGLE_TIME.finditer(strip_dates(text or "")):
        t = _to_time(m.group(2).replace(".", ":") if re.fullmatch(r"\d{1,2}\.\d{2}", m.group(2).strip()) else m.group(2))
        if t:
            prefix = (m.group(1) or ("ku" if m.group(3) else "")).lower()
            out.append({"time": t, "prefix": prefix, "text": m.group(0).strip()})
    return out


_TIME_LIKE = re.compile(r"(?<![\d:.])(\d{1,2})(?::(\d{2}))?\s*(a\.?m\.?|p\.?m\.?)(?![a-z])|(?<![\d:.])(\d{1,2}):(\d{2})(?![\d])",
                        re.I)


def invalid_times(text: str) -> list[dict]:
    """Times the user wrote that are not valid clock times ("25 PM", "7:75 PM", "26:00"):
    [{"raw", "reason"}]. extract_times() skips these silently; a schedule change must report them instead."""
    out = []
    for m in _TIME_LIKE.finditer(strip_dates(text or "")):
        raw = m.group(0).strip()
        if m.group(3):  # with AM/PM
            h, mi = int(m.group(1)), int(m.group(2) or 0)
            if mi > 59:
                out.append({"raw": raw, "reason": "minutes must be between 00 and 59"})
            elif not 1 <= h <= 12:
                out.append({"raw": raw, "reason": f"{h} isn't a valid hour with {m.group(3).replace('.', '').upper()}"})
        else:
            h, mi = int(m.group(4)), int(m.group(5))
            if mi > 59:
                out.append({"raw": raw, "reason": "minutes must be between 00 and 59"})
            elif h > 23:
                out.append({"raw": raw, "reason": "hours must be between 0 and 23"})
    return out


_AMOUNT = r"(\d+(?:\.\d+)?|one|two|three|four|half an?|half|an?|thirty|fifteen|forty[- ]?five|ninety)"
_UNIT = r"(hours?|hrs?|hr|h|minutes?|mins?|min)"
_SHIFT = re.compile(_AMOUNT + r"\s*" + _UNIT + r"\s*(earlier|early|before|sooner|later|late|after|forward|ahead|back)\b")
# "postpone lunch by 1 hour", "push my gym session by 30 minutes": the verb gives the direction, so up to
# three words (the activity) may stand between the verb and "by".
_SHIFT_BY = re.compile(r"\b(earlier|later|before|after|prepone|postpone|delay|push(?:\s+(?:it|this|that))?\s+back|push)"
                       r"(?:\s+[a-z0-9'-]+){0,3}?\s+by\s+" + _AMOUNT + r"\s*" + _UNIT)
_WORD_AMOUNTS = {"one": 1, "two": 2, "three": 3, "four": 4, "a": 1, "an": 1, "thirty": 30, "fifteen": 15,
                 "forty five": 45, "forty-five": 45, "fortyfive": 45, "ninety": 90}


def _amount_minutes(amount: str, unit: str) -> int:
    a = amount.strip()
    if a.startswith("half"):
        n = 0.5
    elif a in _WORD_AMOUNTS:
        n = _WORD_AMOUNTS[a]
        if a in ("thirty", "fifteen", "forty five", "forty-five", "fortyfive", "ninety"):
            return int(n) if unit.startswith("m") else int(n * 60)
    else:
        n = float(a)
    return int(round(n * 60)) if unit.startswith("h") else int(round(n))


def extract_shift(text: str) -> int | None:
    """Relative move in minutes: "30 minutes later" -> 30, "1 hour earlier" -> -60, "push it back by 2 hours"
    -> 120, "prepone by 15 min" -> -15. None when the message has no relative shift."""
    t = (text or "").lower()
    m = _SHIFT.search(t)
    if m:
        mins = _amount_minutes(m.group(1), m.group(2))
        word = m.group(3)
        sign = -1 if word in ("earlier", "early", "before", "sooner") or (word == "back" and not re.search(r"\bpush", t)) else 1
        return mins * sign
    m = _SHIFT_BY.search(t)
    if m:
        mins = _amount_minutes(m.group(2), m.group(3))
        return mins * (-1 if re.match(r"(earlier|before|prepone)", m.group(1)) else 1)
    if re.search(r"\b(prepone|earlier)\b", t) and re.search(r"\b(an|one) ?hour\b", t):
        return -60
    return None


def extract_time_window(text: str) -> dict | None:
    """Requested part of the day: {"name", "start": time, "end": time, "label", "text"} or None.

    Explicit ranges ("between 2 PM and 6 PM", "2-6 PM", "14:00-18:00") win over period words.
    Greetings ("good morning") are not periods. A bare number range without AM/PM or ':' is ignored
    as ambiguous. Night (21:00-05:00) wraps past midnight: end < start.
    """
    if not text:
        return None
    t = strip_dates(text)
    for pat in _TIME_RANGE:
        m = pat.search(t)
        if not m:
            continue
        a, b = m.group(1).strip(), m.group(2).strip()
        if not (_has_meridiem(a) or _has_meridiem(b) or ":" in a + b):
            continue
        if _has_meridiem(b) and not _has_meridiem(a):  # "2-6 PM" -> both PM, unless that inverts the range
            mer = re.search(r"[ap]\.?m\.?", b, re.I).group(0)
            a_try = f"{a} {mer}"
            sa, sb = _to_time(a_try), _to_time(b)
            a = a_try if sa and sb and sa < sb else f"{a} {'am' if mer.lower().startswith('p') else 'pm'}"
        elif _has_meridiem(a) and not _has_meridiem(b):
            b = f"{b} {re.search(r'[ap]\.?m\.?', a, re.I).group(0)}"
        start, end = _to_time(a), _to_time(b)
        if start and end and start != end:
            return {"name": "custom", "start": start, "end": end, "label": f"{_fmt12(start)} – {_fmt12(end)}",
                    "text": m.group(0).strip()}
    low = re.sub(r"\bgood\s+(morning|afternoon|evening|night)\b", " ", t.lower())
    for pattern, name in _PERIOD_WORDS:
        m = re.search(rf"(?<!\w)({pattern})(?!\w)", low)
        if m:
            start, end = PERIODS[name]
            return {"name": name, "start": start, "end": end, "label": f"{name} ({_fmt12(start)} – {_fmt12(end)})",
                    "text": m.group(1)}
    return None

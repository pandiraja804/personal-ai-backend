"""Lightweight language-style detection: English, Tamil script, or Tanglish (romanised Tamil)."""
import re

_TAMIL_SCRIPT = re.compile(r"[஀-௿]")
_TANGLISH_WORDS = {
    "enna", "ennaku", "enaku", "pannanum", "pannu", "pannunga", "panren", "pannen", "panninen", "ippo", "ipo",
    "inniki", "innaiku", "indraiku", "naalaiku", "nalaiku", "naalai", "nethu", "neththu", "epdi", "eppadi",
    "seri", "sari", "illa", "illai", "irukku", "iruku", "venum", "vendam", "romba", "konjam", "aprom", "apram",
    "appuram", "sollu", "solunga", "enakku", "nan", "naan", "unga", "ungaluku", "ku", "la", "da", "pa", "ah",
    "mudinjathu", "mudichiten", "padichen", "saapten", "saptiya", "thoongunen", "vela", "velai", "kathukitten",
    "maathu", "mathu", "maathunga", "aama", "aamaa", "ama", "vaanga", "poitu", "sapadu", "saapadu", "vanakkam", "vannakam", "peyar",
}
# Short particles that are also common English/other words ("LA", "ah", "pa", "NaN", "IPO", "AMA",
# "sari"): they support a Tanglish reading but never decide it on their own.
_AMBIGUOUS = {"la", "da", "pa", "ah", "ku", "nan", "ama", "ipo", "sari"}
_STRONG = {w for w in _TANGLISH_WORDS if len(w) >= 4} - _AMBIGUOUS


def detect_language(text: str) -> str:
    """Return 'ta' (Tamil script), 'tanglish', or 'en'."""
    if not text:
        return "en"
    if _TAMIL_SCRIPT.search(text):
        return "ta"
    words = re.findall(r"[a-zA-Z]+", text.lower())
    strong = sum(1 for w in words if w in _STRONG)
    weak = sum(1 for w in words if w in _TANGLISH_WORDS)
    clear_weak = sum(1 for w in words if w in _TANGLISH_WORDS and w not in _AMBIGUOUS)
    if strong >= 1 or (weak >= 2 and clear_weak >= 1):
        return "tanglish"
    return "en"


LANGUAGE_INSTRUCTIONS = {
    "en": "Reply in clear, friendly English.",
    "ta": "Reply in Tamil (Tamil script). Keep technical terms in English where natural.",
    "tanglish": "The user writes Tanglish (Tamil in Latin letters mixed with English). Reply in the same friendly "
                "Tanglish style, keeping it easy to read.",
}

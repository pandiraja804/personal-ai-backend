"""Deterministic intent detection: normalization + scored rules (no OpenAI needed).

Why scoring instead of "first regex wins": a message often contains words from several intents
("do you remember my name?" = memory words + name words). Each rule contributes evidence:
  strong pattern match  -> +3 each
  weak pattern match    -> +1 each
  negative pattern      -> rule is excluded
The highest score wins; ties are broken by `priority` (more specific intents have higher priority).
A message needs at least one strong match (score >= 3) to leave GENERAL_CHAT.

To add an intent: append an IntentRule to RULES and register a handler with @register_intent(...).
"""
import re
from dataclasses import dataclass, field

# Common spelling mistakes / chat shorthand (applied on word boundaries before matching).
SPELLING = {
    "tmrw": "tomorrow", "tmr": "tomorrow", "tomorow": "tomorrow", "tommorow": "tomorrow", "tommorrow": "tomorrow",
    "tomorroww": "tomorrow", "2moro": "tomorrow", "todays": "today's", "tdy": "today",
    "shedule": "schedule", "schedul": "schedule", "scedule": "schedule", "schdule": "schedule", "sched": "schedule",
    "wat": "what", "wht": "what", "whats": "what's", "plz": "please", "pls": "please", "u": "you", "ur": "your",
    "r": "are", "im": "i'm", "cant": "can't", "dont": "don't", "didnt": "didn't", "nxt": "next",
    "actvity": "activity", "activty": "activity", "activites": "activities", "remeber": "remember", "rember": "remember",
    "motivte": "motivate", "motivat": "motivate", "focous": "focus", "foucs": "focus", "concentate": "concentrate",
    "concentrte": "concentrate", "produtive": "productive", "productve": "productive", "afternon": "afternoon",
    "aftrnoon": "afternoon", "evng": "evening", "eveing": "evening", "mrng": "morning", "morng": "morning",
    "nite": "night", "lern": "learn", "learnig": "learning", "goel": "goal",
}
_SPELL_RE = re.compile(r"\b(" + "|".join(re.escape(k) for k in sorted(SPELLING, key=len, reverse=True)) + r")\b")


def normalize(text: str) -> str:
    t = (text or "").lower().replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    t = _SPELL_RE.sub(lambda m: SPELLING[m.group(1)], t)
    t = re.sub(r"([!?.,])\1+", r"\1", t)
    return re.sub(r"\s+", " ", t).strip()


@dataclass
class IntentRule:
    intent: str
    strong: list[str]
    weak: list[str] = field(default_factory=list)
    negative: list[str] = field(default_factory=list)
    priority: int = 50

    def __post_init__(self):
        self._strong = [re.compile(p, re.I) for p in self.strong]
        self._weak = [re.compile(p, re.I) for p in self.weak]
        self._neg = [re.compile(p, re.I) for p in self.negative]

    def score(self, text: str) -> tuple[int, int]:
        """(strong matches, weak matches); (0, 0) if excluded or no strong match."""
        if any(n.search(text) for n in self._neg):
            return 0, 0
        strong = sum(1 for p in self._strong if p.search(text))
        if not strong:
            return 0, 0
        return strong, sum(1 for p in self._weak if p.search(text))


NAME_QUESTION = (
    r"\bmy (full |first |last )?name\b(?! is\b)|\bwho am i\b|\bwho i am\b|\bwhat do(es)? (you|u) call me\b"
    r"|\b(en|enoda|ennoda|ennudaya)\s+(peru|peyar|per|pera|name)\b|\benna\s+(peru|peyar|per)\b"
    r"|\bnaan\s+yaar(u|a)?\b|\bnan\s+yaar(u|a)?\b|என்\s*(பெயர்|பேர்|பேரு)|நான்\s*யார்"
)
_QUESTION_START = r"^(what|which|how|did|do|does|show|list|when|where|is|are|can you tell)\b"

RULES: list[IntentRule] = [
    # ---- personal
    IntentRule("PROFILE_QUERY", [NAME_QUESTION,
                                 r"\btell me about (myself|me)\b|\bwhat do i do\b|\babout my profile\b|\bmy profile\b",
                                 r"\bmy (current )?(profession|job|occupation|role|career|designation|skills?|interests?)\b",
                                 r"\b(which|what) projects? (am i|do i|have i|did i)\b|\bmy (current )?projects?\b"
                                 r"|\bwhere do i work\b|\bmy (company|employer|experience|background)\b",
                                 r"\b(enna|ennai|ennoda) pa?thi sollu\b|என்னைப் பற்றி"],
               negative=[r"\b(change|update|edit) my (name|profile)\b",
                         # advice about their career/skills is a general question, not a profile lookup
                         r"\b(plan|improve|grow|build|advance|switch|choose|develop) (for )?my\b"
                         r"|\b(advice|tips|suggest\w*|recommend\w*|guidance|ideas?) (for|on|about) my\b"], priority=90),
    IntentRule("PERSONAL_MEMORY_QUERY",
               [r"\bwhat do you (know|remember) about me\b|\bwhat do you remember\b|\bmy memories\b|\babout me\b",
                r"\bdo you remember (my|that|what|when)\b|\bwhat did i tell you\b|\bremember my (learning )?goals?\b"],
               priority=70),
    IntentRule("MEMORY_SAVE", [r"\b(remember|note|save|keep in mind) (that|this)\b|\bsave this( information)?\b",
                               r"\bnyabagam vechuko\b|\bgyabagam\b"],
               negative=[r"\bdo you remember\b", r"\bforget\b"], priority=85),
    IntentRule("MEMORY_FORGET", [r"\bforget (that|this|it|about|my|what)\b|\b(delete|remove) (that|this|the) (memory|information|info)\b",
                                 r"\bmarandhudu\b|\bmaranthudu\b"], priority=88),

    # ---- conversation
    IntentRule("SMALL_TALK", [r"\bhow are (you|u)\b|\bhow('s| is) it going\b|\bhow do you do\b|\bwhat'?s up\b",
                              r"\bwhat can you do\b|\bwhat do you do\b|\bwho are you\b|\bwhat are you\b|\bhelp me\??$",
                              r"\b(tell me )?(a )?joke\b(?!s? (about|on)\b)|\bsomething (funny|interesting)\b(?! (about|on|regarding|related)\b)"
                              r"|\bfun fact\b(?!s? (about|on)\b)|\bmake me (laugh|smile)\b",
                              r"\blet'?s (talk|chat)\b|\btalk to me\b|\bthank(s| you)\b|\bbye\b|\bgood night\b",
                              r"\bhow (is|was) my day( going)?\b|\bhow'?s my day\b",
                              r"\b(epdi|eppadi) (irukk?a|irukeenga|iruka)\b|\bnalla irukk?iya\b|எப்படி இருக்க"],
               negative=[r"\bhelp me (to )?(focus|concentrate|plan|study|learn)\b"], priority=40),
    # Questions about the APP's features. "my schedule"/"my productivity" (the user's own data) never match:
    # the "what is/explain" forms must END at the feature name, and "my" is only allowed before tracker/memory pages.
    IntentRule("APP_HELP", [r"\bhow (does|do) (the |my )?(activity tracker|productivity|personal memory|schedule assistant|"
                            r"dashboard|chatbot|settings|notifications|check-?ins?|my schedule page)( page| module| feature)? work\b",
                            r"^(what|wat) (is|are|does) (the )?(activity tracker|productivity|personal memory|schedule assistant|"
                            r"dashboard|settings|my schedule page)( page| module| feature)?( do| for)?\s*[?.!]*$",
                            r"\bexplain (the )?(activity tracker|productivity|personal memory|schedule assistant|dashboard|settings|"
                            r"my schedule page)( page| module| feature)?\s*[?.!]*$",
                            r"\bwhat can (the )?(personal memory|activity tracker|schedule assistant|productivity|dashboard) do\b",
                            r"\bhow (do|can) i (upload|import|change|edit|update) (my )?(schedule|settings|profile|language|theme|excel|file)\b",
                            r"\bwhere (do|can) i (upload|find|change|see)\b"], priority=60),

    # ---- support
    IntentRule("MOTIVATION", [r"\bmotivat\w*|\bdemotivat\w*|\bencourag\w*|\binspire me\b|\bcheer me up\b",
                              r"\b(feel|feeling|am|i'm) (so |very |really )?(tired|exhausted|low|down|sad|lazy|unmotivated|drained|burnt out|stuck)\b",
                              r"\bgive me (some )?(energy|positive|positivity|motivation)\b|\bpositive (thoughts?|vibes|words)\b",
                              r"\bdon'?t feel like (working|studying|doing|anything)\b|\bprocrastinat\w*|\bbored\b",
                              r"\b(sorvaa?|sorva|mood sari illa|mood illa)\b|ஊக்க"],
               negative=[r"\b(joke|funny|laugh)\b"], priority=55),
    IntentRule("FOCUS_HELP", [r"\bhelp me (to )?(focus|concentrate)\b|\bhow (can|do|should) i (focus|concentrate|stay focused)\b",
                              r"\b(can'?t|cannot|unable to|not able to) (focus|concentrate)\b|\bstay focused\b",
                              r"\b(getting|get|am|i'm) (so |very )?distracted\b|\bkeep (checking|looking at) (my )?phone\b",
                              r"\bfocus (tips?|mode|help|challenge|session|techniques?)\b|\bpomodoro\b",
                              r"\bstart (a )?\d+.?min(ute)?s? (focus|session|timer)\b|\bimprove (my )?(focus|concentration)\b",
                              r"\bconcentrat\w*\b|\bkavanam\b|கவனம்",
                              r"\bhow (can|do|should) i (be|become|get|stay) (more )?productive\b|\bproductivity (tips?|advice|hacks?)\b"],
               negative=[r"\b(last|past) hour\b", r"\bwas distracted (by|for)\b"], priority=60),

    # ---- schedule (read)
    IntentRule("FREE_TIME", [r"\bfree time\b|\bfree slots?\b|\bwhen am i free\b|\bam i free (today|tomorrow|on|at|this|in)\b",
                             r"\bdo i have (any )?(free|spare|empty) (time|slots?)\b|\bfind (me )?(a )?free (slot|time)\b",
                             r"\bavailable (time|slots?)\b|\bspare time\b|\bgaps? in my (schedule|plan|day)\b",
                             r"\bwhen can i (study|work|exercise|learn|read|go|do|fit|schedule)\b",
                             r"\bcan i (schedule|add|fit|book|plan|do|have)\b.*\b(at|from|between)\b\s*\d",
                             r"\booyvu\b"], priority=65),
    IntentRule("CURRENT_ACTIVITY", [r"\b(what('s| is)|what am i) (my )?(current|scheduled) (task|activity|plan|schedule)\b"
                                    r"|\bcurrent (task|activity|schedule|slot)\b|\bwhat am i (supposed|meant) to (be )?(do|doing)\b",
                                    r"\bwhat (should|must|do) i (be )?(do|doing|work on|working on)( right)? now\b"
                                    r"|\bwhat am i doing( right)? now\b|\b(my )?(task|activity|schedule|plan) (right )?now\b"
                                    r"|\b(right )?now\b.*\b(on my|in my) (schedule|plan|calendar)\b",
                                    r"\bam i (free|busy)( right)? now\b|\bam i (free|busy) at the moment\b",
                                    r"\bippo\b|\bipo\b|இப்போ"],
               weak=[r"\bwhat\b|\bdoing\b|\bshould\b|\bplan\b|\bnow\b|\bcurrently\b"], negative=[r"\bfrom now\b"],
               priority=35),
    IntentRule("NEXT_ACTIVITY", [r"\bwhat('s| is)?( my)? next\b\s*[?.!]*$|\bwhat (comes|is coming) next\b",
                                 r"\b(my )?next (task|activity|item|class|session|meeting|event|appointment|slot|block|one)\b"
                                 r"|\bnext (thing )?(on|in) my (schedule|plan|list|calendar)\b|\bmy next\b",
                                 r"\bupcoming (tasks?|activit\w*|schedule|events?|plans?|items?|meetings?)\b|\bwhat('s| is) upcoming\b",
                                 r"\bwhat (should|do|can|must) i (do|work on|be doing) next\b|\bwhat('s| is) next for me\b",
                                 r"\bafter (that|this)\b|\badutha\b|\baduthu\b|அடுத்த"],
               weak=[r"\btask|activity|plan|schedule|do\b|\bnext\b|\bupcoming\b"],
               negative=[r"\bnext (week|month|year)\b"], priority=45),
    IntentRule("WEEK_PLAN", [r"\b(my|this week'?s|the week'?s) (weekly )?(plan|plans|schedule|agenda)\b.*\bweek\b"
                             r"|\bweek'?s? (plan|schedule|agenda)\b|\bweekly (schedule|plan)\b|\bplan for (the|this) week\b",
                             r"\b(schedule|plan|plans|agenda|tasks|activities) (for )?this week\b"
                             r"|\bwhat (do i have|am i doing|is on)( on)?( for)? this week\b|\bindha vaaram\b"],
               negative=[r"\bproductiv|\bcompare\b|\breport\b|\breview\b"], priority=40),
    IntentRule("TOMORROW_PLAN", [r"\btomorrow'?s? (plan|plans|schedule|agenda|timetable|tasks|activities)\b"
                                 r"|\b(plan|plans|schedule|agenda|timetable|tasks|activities) (for )?tomorrow\b",
                                 r"\bwhat (do i have|am i doing|should i do|is on|'s on|is my plan|'s my plan)\b.*\btomorrow\b"
                                 r"|\bmy (plan|schedule|day) tomorrow\b|^tomorrow\W*$",
                                 r"\bnaalaiku\b|\bnalaiku\b|\bnaalai\b|நாளை"],
               weak=[r"\bplan|schedule|activit|doing\b|\btomorrow\b"], priority=30),
    IntentRule("TODAY_PLAN", [r"\b(my|today'?s|the day'?s) (plan|plans|schedule|agenda|timetable|activities|tasks)\b"
                              r"|\b(plan|plans|schedule|agenda|timetable|activities|tasks) (for )?(today|tonight)\b",
                              r"\bwhat am i doing\b|\bwhat do i have\b|\bwhat('s| is) on my (plate|calendar|day|schedule|agenda)\b",
                              r"\b(show|list|give|tell)( me)?( my| the)? (plan|plans|schedule|agenda|timetable|tasks)\b"
                              r"|^(today|plan|plans|schedule|agenda|timetable)\W*$",
                              r"\binniki\b|\binnaiku\b|\bindraiku\b|\binniku\b|இன்று"],
               weak=[r"\bplan\b|\bschedule\b|\btoday\b|\bactivities\b"], priority=20),

    # ---- tracker / goals / productivity / learning
    IntentRule("TRACKER_QUERY", [r"\bwhat (did|have) i (complete|completed|finish|finished|do|done|accomplish|achieve)\w*\b",
                                 r"\bhow (many|much) (hours|time) (did|have) i (track|tracked|work|worked|log|logged)\b",
                                 r"\b(hours|time) (tracked|logged|worked)\b|\btracked (time|hours)\b",
                                 r"\b(pending|remaining|unfinished) (activities|tasks|check-?ins?)\b|\bwhat('s| is| are) (still )?pending\b",
                                 r"\b(activities|tasks|check-?ins?) (are |is )?(still )?(pending|remaining|left)\b",
                                 r"\bdid i miss\b|\bmissed check-?ins?\b|\bcheck-?in status\b",
                                 r"\bshow (me )?my (completed|tracked|finished) (activities|tasks|work)\b"],
               negative=[r"\b(learn|learnt|learned|study|studied)\b", r"\bgoals?\b"], priority=75),
    IntentRule("ACTIVITY_CHECKIN", [r"\b(last|past) (hour|\d+ hours?|two hours|2 hours)\b|\bi've been\b",
                                    r"\bi (was|did|worked|studied|learned|learnt|had|spent)\b",
                                    r"\bpanninen\b|\bpadichen\b|\bkathukitten\b"],
               negative=[_QUESTION_START, r"\?$"], priority=50),
    IntentRule("DAILY_GOALS", [r"\bmy goals?\b|\btoday'?s goals?\b|\bgoals? (for )?today\b|\bpriorit\w+ (for )?today\b",
                               r"\b(add|set|new|create) (a )?goal\b|\bpending goals?\b|\bgoal (status|progress)\b",
                               r"\bdid i (complete|finish|achieve|meet) my goals?\b|\bmark .*goal.* (done|complete|completed|achieved)\b"],
               negative=[r"\bremember my (learning )?goals?\b"], priority=80),
    IntentRule("PRODUCTIVITY_REPORT", [r"\bmy (productivity|report|summary|analysis|performance|progress report)\b"
                                       r"|\b(productivity|daily|weekly|monthly|day'?s|week'?s|month'?s) (report|summary|analysis|score|review)\b"
                                       r"|\bhow productive (was|am|have|were) i\b|\bhow did i do\b|\banaly[sz]e my\b",
                                       r"\b(review|recap) (of )?(my|the|this|today'?s|this week'?s) (day|week|month)\b"
                                       r"|\b(daily|weekly) review\b|\bhow was my (day|week|month)\b|\bhow('s| is) my week( going)?\b",
                                       r"\b(show|view|see|check|get|give)( me)? (my|the)( (daily|weekly|monthly|today'?s|this week'?s))? "
                                       r"(productivity|report|summary|analysis|performance|progress)\b"
                                       # "give me the summary OF World War 2" is a general request, not a report
                                       r"(?! (of|on|about|for|regarding)\b)"
                                       r"|\bmy (daily|weekly|monthly) (productivity|report|summary|analysis|performance)\b",
                                       r"\bfocus (score|ratio)\b|\badherence\b|\btrends?\b|\bcompare (this|last) week\b",
                                       r"\b(wasting|wasted|waste) (my )?time\b|\btime wastage\b|\bwhere (am i|did i) (wasting|waste|lose|losing)\b"],
               negative=[r"\blearning (progress|report|summary)\b"], priority=55),
    IntentRule("LEARNING_PROGRESS", [r"\bwhat should i (learn|study)\b|\bwhat (did|have) i (learn|learnt|learned|study|studied)\b",
                                     r"\blearning (progress|status|summary|history|time|report)\b|\bmy learning\b|\bstudy progress\b",
                                     r"\bwhat am i (learning|studying)\b|\btopics?\b.*\b(completed|covered|learn\w*)\b",
                                     r"\bwhat\b.*\bam i (currently )?(learning|studying)\b",
                                     r"\bwhat should i learn next\b|\bstudy plan\b|\bplan (for|my) (study|studies|learning)\b",
                                     r"\b(time|hours) (did i )?(spen[dt]|spent)( on)? learning\b|\bhow much .*(learn|stud)\w*\b",
                                     r"\benna padikk?anum\b|\benna kathukk?anum\b"],
               negative=[r"\bremember\b"], priority=78),

    # ---- schedule (write)
    IntentRule("SCHEDULE_ADD", [r"^(please |can you |could you )?(add|create|book|insert|put|set up)\b",
                                r"^(please )?schedule (a|an|my)\b|\b(add pannu|serthu|sethu)\b|சேர்"],
               negative=[r"\bgoal\b", r"\bmemory\b"], priority=82),
    IntentRule("SCHEDULE_UPDATE", [r"\b(change|move|reschedule|shift|postpone|prepone|cancel|maathu|mathu|maathunga)\b",
                                   # "push gym by 30 minutes", "delay lunch by an hour" (relative moves)
                                   r"\b(push|delay)\b(\s+\S+){0,4}\s+by\s+(\d+|an?|one|two|half)\b"],
               negative=[r"\b(change|update) my (name|profile|settings|language|theme)\b", r"^how (do|can) i\b",
                         # noun / figurative uses ("climate change", "move on") and essay/explain requests
                         r"\bclimate change\b|\bchange (management|of heart)\b|\bmove on\b|\bcancel culture\b"
                         r"|\bparadigm shift\b|\bshift (key|work|in)\b",
                         r"^(write|explain|describe|define|summari[sz]e|what is|what are|what was|why|tell me about"
                         r"|how to)\b"],
               priority=80),
    IntentRule("ACTIVITY_COMPLETE", [r"\bmark(ed)?\b.*\b(as )?(done|complete|completed|finished)\b|\b(completed|finished)\b",
                                     r"\bdone with\b|\b(is|are) (done|completed|finished)\b",
                                     r"\b(mudichiten|mudichitten|mudinjathu)\b|முடித்துவிட்டேன்|முடிந்தது"],
               negative=[_QUESTION_START, r"\bgoals?\b", r"\btopics?\b"], priority=70),
]

GREETING_RE = re.compile(r"^\s*(hi+|hello+|helo|hey+|hai|hii|vanakkam|vannakam|greetings|good (morning|afternoon|evening)"
                         r"|வணக்கம்)\b[\s,!.]*", re.I)


def score_intents(text: str) -> list[tuple[str, int, int]]:
    """[(intent, score, priority)] best first, for every rule with at least one strong match.

    Ranking: more strong matches first, then the more specific intent (priority), then weak evidence.
    Weak words ("plan", "what") can never make a generic intent beat a specific strong match."""
    t = normalize(text)
    ranked = []
    for r in RULES:
        strong, weak = r.score(t)
        if strong:
            ranked.append((r.intent, strong * 3 + weak, r.priority, strong, weak))
    ranked.sort(key=lambda s: (-s[3], -s[2], -s[4]))
    return [(i, sc, pr) for i, sc, pr, _s, _w in ranked]


def best_intent(text: str) -> tuple[str, int, list]:
    ranked = score_intents(text)
    if not ranked:
        return "GENERAL_CHAT", 0, []
    return ranked[0][0], ranked[0][1], ranked

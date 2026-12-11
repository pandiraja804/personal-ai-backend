"""English Learning Assistant: vocabulary practice, learning stats and the starter word list.

Practice questions are built from the shared word list. A question is identified by (word_id, type) and the
server rebuilds the correct answer from the word when checking, so the browser never decides what is right.

Question types
- meaning:    "What does <word> mean?"            options: Tamil meanings
- word:       "Which English word means <tamil>?" options: English words
- definition: "Which word means: <definition>?"   options: English words (multiple choice)
- fill_blank: an example sentence with the word replaced by ___; options: English words
- sentence:   the learner writes their own sentence with the word; checked for the word and a minimum
              length, never scored (whether a free sentence is correct needs a teacher, not a string match)

Results are stored on the learner's own progress row for the word (english_user_progress.attempts and
score = share of answers correct), the same columns the review flow updates, so a word's accuracy covers
practice and review. A word answered wrongly often (score below DIFFICULT_BELOW) is a "difficult word".
No extra tables: practising a word that is not learned yet creates its row with status "learning".
"""
import random
import re

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from ..extensions import db
from ..models.english import EnglishUserProgress, EnglishVocabulary, normalize_word
from ..utils.errors import ValidationError
from . import english_progress_service as progress
from . import english_vocabulary_service as vocab
from .english_grammar_grading import normalize_text
from .english_import_service import import_rows, starter_rows

CHOICE_TYPES = ("meaning", "word", "definition", "fill_blank")
PRACTICE_TYPES = CHOICE_TYPES + ("sentence",)
SOURCES = ("today", "learned", "difficult", "words")
OPTION_COUNT = 4
MAX_QUESTIONS = 50  # a whole day at the largest daily goal
MAX_SENTENCE = 300
MIN_SENTENCE_WORDS = 3
DIFFICULT_BELOW = 0.7
BLANK = "___"
MAX_CANDIDATES = 400  # distractors are sampled from at most this many words


# ---------------------------------------------------------------- helpers

def _word_pattern(word: str) -> re.Pattern:
    return re.compile(r"(?<![A-Za-z])" + re.escape(word) + r"(?![A-Za-z])", re.IGNORECASE)


def _blank_example(w: EnglishVocabulary) -> dict | None:
    """The first example that contains the word itself, with the word replaced by ___."""
    pattern = _word_pattern(w.word)
    for ex in w.examples or []:
        en = (ex or {}).get("en") or ""
        if pattern.search(en):
            return {"en": pattern.sub(BLANK, en, count=1), "ta": (ex or {}).get("ta")}
    return None


def _effective_type(w: EnglishVocabulary, qtype: str) -> str:
    """Fall back to a type the word can support (no definition / no example containing the word)."""
    if qtype == "definition" and not w.simple_definition:
        return "meaning"
    if qtype == "fill_blank" and _blank_example(w) is None:
        return "word"
    return qtype


def _correct_answer(w: EnglishVocabulary, qtype: str) -> str:
    return w.tamil_meaning if qtype == "meaning" else w.word


def _distractors(w: EnglishVocabulary, qtype: str, rng: random.Random) -> list[str]:
    """Three wrong options from other words, preferring the same part of speech (no clue from grammar)."""
    field = EnglishVocabulary.tamil_meaning if qtype == "meaning" else EnglishVocabulary.word
    correct_key = normalize_text(_correct_answer(w, qtype))
    picked: list[str] = []
    seen = {correct_key}
    for same_pos in (True, False):
        query = select(field).where(EnglishVocabulary.id != w.id)
        query = query.where(EnglishVocabulary.part_of_speech == w.part_of_speech) if same_pos else query
        candidates = list(db.session.scalars(query.order_by(EnglishVocabulary.id).limit(MAX_CANDIDATES)))
        rng.shuffle(candidates)
        for value in candidates:
            key = normalize_text(value or "")
            if key and key not in seen:
                seen.add(key)
                picked.append(value)
            if len(picked) == OPTION_COUNT - 1:
                return picked
    return picked


def _question(w: EnglishVocabulary, qtype: str, rng: random.Random) -> dict:
    qtype = _effective_type(w, qtype)
    q = {"id": f"{w.id}:{qtype}", "word_id": w.id, "type": qtype, "part_of_speech": w.part_of_speech,
         "difficulty": w.difficulty, "word": None, "prompt": "", "prompt_ta": None, "sentence": None,
         "options": None}
    if qtype == "sentence":
        q.update(word=w.word, prompt=f"Write your own sentence using “{w.word}”.",
                 prompt_ta=f"“{w.word}” ({w.tamil_meaning}) என்ற சொல்லைப் பயன்படுத்தி ஒரு வாக்கியம் எழுதுங்கள்.")
        return q
    if qtype == "meaning":
        q.update(word=w.word, prompt=f"What is the Tamil meaning of “{w.word}”?")
    elif qtype == "word":
        q.update(prompt="Which English word has this meaning?", prompt_ta=w.tamil_meaning)
    elif qtype == "definition":
        q.update(prompt=f"Which word means: “{w.simple_definition}”?")
    else:  # fill_blank
        ex = _blank_example(w)
        q.update(prompt="Choose the word that completes the sentence.", sentence=ex["en"], prompt_ta=ex["ta"])
    options = _distractors(w, qtype, rng) + [_correct_answer(w, qtype)]
    rng.shuffle(options)
    q["options"] = options
    return q


def _clean_type(qtype) -> str:
    if qtype not in PRACTICE_TYPES:
        raise ValidationError(f"'type' must be one of: {', '.join(PRACTICE_TYPES)}.")
    return qtype


# ---------------------------------------------------------------- building a practice set

def _words_for(user_id: int, source: str, word_ids: list[int] | None, limit: int) -> list[EnglishVocabulary]:
    if source == "words":
        if not word_ids:
            raise ValidationError("'word_ids' is required when source is 'words'.")
        found = {w.id: w for w in db.session.scalars(select(EnglishVocabulary).where(
            EnglishVocabulary.id.in_(word_ids)))}
        missing = [i for i in word_ids if i not in found]
        if missing:
            raise ValidationError(f"Unknown word id(s): {', '.join(map(str, missing))}.")
        return [found[i] for i in word_ids]
    base = select(EnglishVocabulary).join(EnglishUserProgress, EnglishUserProgress.word_id == EnglishVocabulary.id) \
        .where(EnglishUserProgress.user_id == user_id, EnglishUserProgress.item_type == "word")
    if source == "today":
        ids = [w["id"] for w in vocab.daily_words(user_id)["words"]]
        found = {w.id: w for w in db.session.scalars(select(EnglishVocabulary).where(EnglishVocabulary.id.in_(ids)))}
        return [found[i] for i in ids if i in found][:limit]
    if source == "learned":
        learned = list(db.session.scalars(base.where(EnglishUserProgress.status == "learned")
                                          .order_by(EnglishVocabulary.id)))
        return random.sample(learned, min(limit, len(learned)))
    # difficult: answered at least once and mostly wrong, weakest first
    return list(db.session.scalars(base.where(EnglishUserProgress.attempts > 0,
                                              EnglishUserProgress.score < DIFFICULT_BELOW)
                                   .order_by(EnglishUserProgress.score, EnglishUserProgress.attempts.desc(),
                                             EnglishVocabulary.id).limit(limit)))


def build_practice(user_id: int, source: str = "today", word_ids: list[int] | None = None,
                   limit: int = 10, types: list[str] | None = None, seed: int | None = None) -> dict:
    """A practice set. One word -> one question of each type; several words -> one question per word,
    rotating through the types so a set of five covers all of them."""
    if source not in SOURCES:
        raise ValidationError(f"'source' must be one of: {', '.join(SOURCES)}.")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_QUESTIONS:
        raise ValidationError(f"'limit' must be between 1 and {MAX_QUESTIONS}.")
    types = [_clean_type(t) for t in (types or PRACTICE_TYPES)]
    if word_ids is not None and (len(word_ids) > MAX_QUESTIONS or len(set(word_ids)) != len(word_ids)):
        raise ValidationError(f"'word_ids' must list at most {MAX_QUESTIONS} different words.")
    words = _words_for(user_id, source, word_ids, limit)
    rng = random.Random(seed)
    if len(words) == 1:
        pairs = [(words[0], t) for t in types]
    else:
        pairs = [(w, types[i % len(types)]) for i, w in enumerate(words)]
    questions = [_question(w, t, rng) for w, t in pairs[:MAX_QUESTIONS]]
    return {"source": source, "total": len(questions), "questions": questions}


# ---------------------------------------------------------------- checking an answer

def _explanation(w: EnglishVocabulary) -> dict:
    ex = (w.examples or [None])[0] or {}
    return {"word": w.word, "tamil_meaning": w.tamil_meaning, "definition": w.simple_definition,
            "part_of_speech": w.part_of_speech, "example_en": ex.get("en"), "example_ta": ex.get("ta")}


def _chosen_note(w: EnglishVocabulary, qtype: str, given: str) -> str | None:
    """For a wrong choice, what the chosen option actually means (when it is a word in the list)."""
    if qtype == "meaning":
        other = db.session.scalar(select(EnglishVocabulary).where(
            EnglishVocabulary.tamil_meaning == given, EnglishVocabulary.id != w.id).limit(1))
        return f"“{given}” is the meaning of “{other.word}”." if other else None
    other = db.session.scalar(select(EnglishVocabulary).where(
        EnglishVocabulary.word_normalized == normalize_word(given), EnglishVocabulary.id != w.id).limit(1))
    return f"“{other.word}” means {other.tamil_meaning}." if other else None


def _record(user_id: int, word_id: int, correct: bool) -> EnglishUserProgress:
    for attempt in range(2):
        p = vocab._progress(user_id, word_id)
        if p is None:
            p = EnglishUserProgress(user_id=user_id, item_type="word", word_id=word_id, status="learning",
                                    attempts=0, review_count=0)
            db.session.add(p)
        prev = p.attempts or 0
        right = round((p.score or 0) * prev) + (1 if correct else 0)
        p.attempts = prev + 1
        p.score = round(right / p.attempts, 4)
        try:
            db.session.commit()
            return p
        except IntegrityError:  # the row was created by a parallel request: retry on it
            db.session.rollback()
            if attempt:
                raise
    raise AssertionError("unreachable")


def _forms(word: str) -> set[str]:
    """The word and its regular forms (work -> works, worked, working; make -> making; study -> studies)."""
    w = normalize_word(word)
    forms = {w, w + "s", w + "es", w + "ed", w + "d", w + "ing"}
    if w.endswith("e"):
        forms |= {w[:-1] + "ing"}
    if w.endswith("y") and len(w) > 2:
        forms |= {w[:-1] + "ies", w[:-1] + "ied"}
    if len(w) > 2 and w[-1] not in "aeiouwxy" and w[-2] in "aeiou" and w[-3] not in "aeiou":
        forms |= {w + w[-1] + "ed", w + w[-1] + "ing"}  # stop -> stopped, run -> running
    return forms


def _uses_word(word: str, text: str) -> bool:
    if " " in word.strip():  # phrases / phrasal verbs: the phrase itself
        return bool(_word_pattern(word).search(text))
    forms = _forms(word)
    return any(t.lower() in forms for t in re.findall(r"[A-Za-z]+", text))


def _check_sentence(w: EnglishVocabulary, text: str) -> tuple[bool, list[str]]:
    feedback = []
    words = re.findall(r"[A-Za-z']+", text)
    uses_word = _uses_word(w.word, text)
    if not uses_word:
        feedback.append(f"Use the word “{w.word}” in your sentence.")
    if len(words) < MIN_SENTENCE_WORDS:
        feedback.append(f"Write at least {MIN_SENTENCE_WORDS} words.")
    if uses_word and len(words) >= MIN_SENTENCE_WORDS:
        if not text[:1].isupper():
            feedback.append("Tip: start the sentence with a capital letter.")
        if text[-1:] not in ".!?":
            feedback.append("Tip: end the sentence with a full stop (.), ? or !.")
    return uses_word and len(words) >= MIN_SENTENCE_WORDS, feedback


def check_answer(user_id: int, word_id, qtype, answer) -> dict:
    w = vocab._word_or_404(word_id)
    qtype = _clean_type(qtype)
    if not isinstance(answer, str) or not answer.strip():
        raise ValidationError("'answer' must be non-empty text.")
    answer = " ".join(answer.split())
    if len(answer) > MAX_SENTENCE:
        raise ValidationError(f"'answer' must be at most {MAX_SENTENCE} characters.")
    if qtype != "sentence" and _effective_type(w, qtype) != qtype:
        raise ValidationError(f"Word {w.id} has no '{qtype}' question.")

    result = {"word_id": w.id, "type": qtype, "answer": answer, "explanation": _explanation(w)}
    if qtype == "sentence":
        accepted, feedback = _check_sentence(w, answer)
        progress.record_activity(user_id)
        result.update(scored=False, is_correct=None, accepted=accepted, feedback=feedback,
                      correct_answer=None, chosen_note=None)
    else:
        correct_answer = _correct_answer(w, qtype)
        is_correct = normalize_text(answer) == normalize_text(correct_answer)
        p = _record(user_id, w.id, is_correct)
        progress.record_activity(user_id)
        result.update(scored=True, is_correct=is_correct, accepted=None, feedback=[],
                      correct_answer=correct_answer,
                      chosen_note=None if is_correct else _chosen_note(w, qtype, answer),
                      word_stats={"attempts": p.attempts, "correct": round(p.score * p.attempts),
                                  "accuracy_pct": round(p.score * 100, 1)})
    result["stats"] = stats(user_id)
    return result


# ---------------------------------------------------------------- learning stats

def stats(user_id: int) -> dict:
    """Everything the progress panel shows, from the database (never estimated in the browser)."""
    profile = progress.get_profile(user_id)
    today = vocab._today_summary(user_id)
    base = [EnglishUserProgress.user_id == user_id, EnglishUserProgress.item_type == "word"]
    learned_total = db.session.scalar(select(func.count(EnglishUserProgress.id)).where(
        *base, EnglishUserProgress.status == "learned"))
    rows = db.session.execute(select(EnglishUserProgress.attempts, EnglishUserProgress.score).where(
        *base, EnglishUserProgress.attempts > 0)).all()
    answered = sum(a for a, _ in rows)
    correct = sum(round((s or 0) * a) for a, s in rows)
    difficult = sum(1 for _, s in rows if (s or 0) < DIFFICULT_BELOW)
    review = vocab.review_due(user_id, limit=1)
    return {"total_words": db.session.scalar(select(func.count(EnglishVocabulary.id))),
            "goal": today["goal"], "learned_today": today["learned_today"],
            "remaining_today": max(today["goal"] - today["learned_today"], 0), "goal_completed": today["completed"],
            "learned_total": learned_total, "answered": answered, "correct": correct,
            "accuracy_pct": round(correct * 100 / answered, 1) if answered else None,
            "difficult_words": difficult, "review_due": review["due"],
            "streak": progress.effective_streak(profile), "longest_streak": profile.longest_streak}


# ---------------------------------------------------------------- starter word list (administrators)

def load_starter_words() -> dict:
    """Add the curated starter list (app/data/english/vocabulary). Only missing words are added: words that
    already exist are left exactly as they are (an administrator's edits are never overwritten), so this
    is safe to run any number of times."""
    report = import_rows(starter_rows(), update_existing=False, source="curated", reviewed=False)
    d = report.to_dict()
    d["total_words"] = db.session.scalar(select(func.count(EnglishVocabulary.id)))
    return d

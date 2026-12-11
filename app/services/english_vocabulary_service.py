"""English Learning Assistant: vocabulary.

Words are shared by every user; what a user has saved, learned and reviewed is stored per user
(english_saved_words / english_user_progress, always filtered by user_id).

- Daily words: the learner's daily goal (5, 10, 20, 30 or 50). Words learned today stay in today's list, the rest
  is filled with the next unlearned words at the learner's level (most common first), so the list is
  stable through the day and today's progress = words learned today / goal.
- Word of the day: the same word for everyone on a given calendar day (in each user's timezone).
- Review: simple spaced repetition. Remembered -> the next review moves further out
  (1, 3, 7, 14, 30, 60, 120 days); forgotten -> back to tomorrow.
"""
from datetime import datetime, time, timedelta, timezone

from sqlalchemy import case, func, or_, select
from sqlalchemy.exc import IntegrityError

from ..extensions import db
from ..models.base import ser
from ..models.english import (LEVELS, PARTS_OF_SPEECH, EnglishQuizQuestion, EnglishSavedWord, EnglishUserProgress,
                              EnglishVocabulary)
from ..utils.datetime_utils import get_tz, today_local, utcnow_naive
from ..utils.errors import AppError, ConflictError, NotFoundError, ValidationError
from ..utils.validators import like_pattern
from . import english_progress_service as progress
from .english_import_service import RowError, validate_row

REVIEW_DAYS = (1, 3, 7, 14, 30, 60, 120)
LEVEL_ORDER = {"beginner": ("beginner", "intermediate", "advanced"),
               "intermediate": ("intermediate", "beginner", "advanced"),
               "advanced": ("advanced", "intermediate", "beginner")}


# ---------------------------------------------------------------- helpers

def _today_bounds_utc() -> tuple[datetime, datetime]:
    """Start/end of the user's local today, as naive UTC (how timestamps are stored)."""
    start = datetime.combine(today_local(), time.min, tzinfo=get_tz())
    end = start + timedelta(days=1)
    return (start.astimezone(timezone.utc).replace(tzinfo=None), end.astimezone(timezone.utc).replace(tzinfo=None))


def _word_or_404(word_id) -> EnglishVocabulary:
    if isinstance(word_id, bool) or not isinstance(word_id, int) or word_id < 1:
        raise ValidationError("'word_id' must be a positive whole number.")
    word = db.session.get(EnglishVocabulary, word_id)
    if word is None:
        raise NotFoundError(f"Word {word_id} not found.")
    return word


def _progress(user_id: int, word_id: int) -> EnglishUserProgress | None:
    return db.session.scalar(select(EnglishUserProgress).where(EnglishUserProgress.user_id == user_id,
                                                               EnglishUserProgress.word_id == word_id))


def with_user_state(user_id: int, words: list[EnglishVocabulary]) -> list[dict]:
    """Word dicts plus this user's saved / learned / review state (two queries for any number of words)."""
    ids = [w.id for w in words]
    saved, prog = set(), {}
    if ids:
        saved = set(db.session.scalars(select(EnglishSavedWord.word_id).where(
            EnglishSavedWord.user_id == user_id, EnglishSavedWord.word_id.in_(ids))))
        prog = {p.word_id: p for p in db.session.scalars(select(EnglishUserProgress).where(
            EnglishUserProgress.user_id == user_id, EnglishUserProgress.word_id.in_(ids)))}
    out = []
    for w in words:
        p = prog.get(w.id)
        d = w.to_dict()
        d.update({"saved": w.id in saved, "learned": bool(p and p.status == "learned"),
                  "learned_at": ser(p.completed_at) if p and p.status == "learned" else None,
                  "next_review_at": ser(p.next_review_at) if p and p.status == "learned" else None})
        out.append(d)
    return out


# ---------------------------------------------------------------- browse / search

def list_words(user_id: int, *, q: str | None = None, difficulty: str | None = None,
               part_of_speech: str | None = None, status: str | None = None, saved_only: bool = False,
               limit: int = 50, offset: int = 0) -> tuple[list[dict], int]:
    if difficulty and difficulty not in LEVELS:
        raise ValidationError(f"'difficulty' must be one of: {', '.join(LEVELS)}.")
    if part_of_speech and part_of_speech not in PARTS_OF_SPEECH:
        raise ValidationError(f"'part_of_speech' must be one of: {', '.join(PARTS_OF_SPEECH)}.")
    if status and status not in ("learned", "not_learned"):
        raise ValidationError("'status' must be learned or not_learned.")
    query = select(EnglishVocabulary)
    if q:
        query = _search_filter(query, q)
    if difficulty:
        query = query.where(EnglishVocabulary.difficulty == difficulty)
    if part_of_speech:
        query = query.where(EnglishVocabulary.part_of_speech == part_of_speech)
    learned_ids = select(EnglishUserProgress.word_id).where(EnglishUserProgress.user_id == user_id,
                                                           EnglishUserProgress.status == "learned",
                                                           EnglishUserProgress.word_id.is_not(None))
    if status == "learned":
        query = query.where(EnglishVocabulary.id.in_(learned_ids))
    elif status == "not_learned":
        query = query.where(EnglishVocabulary.id.not_in(learned_ids))
    if saved_only:
        query = query.where(EnglishVocabulary.id.in_(
            select(EnglishSavedWord.word_id).where(EnglishSavedWord.user_id == user_id)))
    total = db.session.scalar(select(func.count()).select_from(query.subquery()))
    order = [_search_rank(q)] if q else []
    order += [EnglishVocabulary.frequency_rank.is_(None), EnglishVocabulary.frequency_rank,
              EnglishVocabulary.word_normalized, EnglishVocabulary.id]
    words = db.session.scalars(query.order_by(*order).limit(limit).offset(offset)).all()
    return with_user_state(user_id, words), total


def _clean_query(q: str) -> str:
    q = " ".join((q or "").split())
    if not q:
        raise ValidationError("'q' is required.")
    if len(q) > 100:
        raise ValidationError("'q' must be at most 100 characters.")
    return q


def _search_filter(query, q: str):
    pattern = like_pattern(_clean_query(q).lower())
    return query.where(or_(EnglishVocabulary.word_normalized.like(pattern, escape="\\"),
                           func.lower(EnglishVocabulary.tamil_meaning).like(pattern, escape="\\"),
                           func.lower(EnglishVocabulary.simple_definition).like(pattern, escape="\\")))


def _search_rank(q: str):
    """Exact word first, then words starting with the query, then other matches."""
    qn = _clean_query(q).lower()
    prefix = like_pattern(qn)[1:]  # "abc%" (escaped)
    return case((EnglishVocabulary.word_normalized == qn, 0),
                (EnglishVocabulary.word_normalized.like(prefix, escape="\\"), 1),
                else_=2)


def search(user_id: int, q: str, limit: int = 20) -> list[dict]:
    return list_words(user_id, q=_clean_query(q), limit=limit)[0]


def get_word(user_id: int, word_id: int) -> dict:
    return with_user_state(user_id, [_word_or_404(word_id)])[0]


# ---------------------------------------------------------------- daily words / word of the day

def daily_words(user_id: int) -> dict:
    profile = progress.get_profile(user_id)
    goal = profile.daily_word_goal
    start, end = _today_bounds_utc()
    learned_today = db.session.scalars(
        select(EnglishVocabulary).join(EnglishUserProgress, EnglishUserProgress.word_id == EnglishVocabulary.id)
        .where(EnglishUserProgress.user_id == user_id, EnglishUserProgress.status == "learned",
               EnglishUserProgress.completed_at >= start, EnglishUserProgress.completed_at < end)
        .order_by(EnglishUserProgress.completed_at, EnglishVocabulary.id)).all()
    remaining = max(goal - len(learned_today), 0)
    fresh = []
    if remaining:
        learned_ids = select(EnglishUserProgress.word_id).where(EnglishUserProgress.user_id == user_id,
                                                               EnglishUserProgress.status == "learned",
                                                               EnglishUserProgress.word_id.is_not(None))
        pref = LEVEL_ORDER[profile.level]
        level_rank = case({lvl: i for i, lvl in enumerate(pref)}, value=EnglishVocabulary.difficulty)
        fresh = db.session.scalars(
            select(EnglishVocabulary).where(EnglishVocabulary.id.not_in(learned_ids))
            .order_by(level_rank, EnglishVocabulary.frequency_rank.is_(None), EnglishVocabulary.frequency_rank,
                      EnglishVocabulary.id).limit(remaining)).all()
    words = with_user_state(user_id, list(learned_today) + list(fresh))
    return {"date": today_local().isoformat(), "goal": goal, "level": profile.level,
            "learned_today": len(learned_today), "remaining": remaining,
            "completed": len(learned_today) >= goal, "words": words,
            "streak": progress.effective_streak(profile)}


def word_of_the_day(user_id: int) -> dict | None:
    total = db.session.scalar(select(func.count(EnglishVocabulary.id)))
    if not total:
        return None
    day = today_local()
    index = (day.toordinal() * 7919) % total  # deterministic per calendar day, spread across the list
    word = db.session.scalar(select(EnglishVocabulary).order_by(EnglishVocabulary.id).offset(index).limit(1))
    return {"date": day.isoformat(), "word": with_user_state(user_id, [word])[0]}


# ---------------------------------------------------------------- favourites

def save_word(user_id: int, word_id, note: str | None = None) -> tuple[dict, bool]:
    word = _word_or_404(word_id)
    if note is not None:
        if not isinstance(note, str):
            raise ValidationError("'note' must be text.")
        note = note.strip()[:500] or None
    row = db.session.scalar(select(EnglishSavedWord).where(EnglishSavedWord.user_id == user_id,
                                                           EnglishSavedWord.word_id == word.id))
    created = row is None
    if created:
        db.session.add(EnglishSavedWord(user_id=user_id, word_id=word.id, note=note))
    elif note is not None:
        row.note = note
    try:
        db.session.commit()
    except IntegrityError:  # saved concurrently by another request: already saved is the desired state
        db.session.rollback()
        created = False
    return get_word(user_id, word.id), created


def unsave_word(user_id: int, word_id) -> dict:
    word = _word_or_404(word_id)
    row = db.session.scalar(select(EnglishSavedWord).where(EnglishSavedWord.user_id == user_id,
                                                           EnglishSavedWord.word_id == word.id))
    if row:
        db.session.delete(row)
        db.session.commit()
    return {"removed": row is not None, "word": get_word(user_id, word.id)}


# ---------------------------------------------------------------- learned / review

def set_learned(user_id: int, word_id, learned: bool = True) -> dict:
    if not isinstance(learned, bool):
        raise ValidationError("'learned' must be true or false.")
    word = _word_or_404(word_id)
    now = utcnow_naive()
    for attempt in range(2):
        p = _progress(user_id, word.id)
        if learned:
            if p is None:
                p = EnglishUserProgress(user_id=user_id, item_type="word", word_id=word.id, attempts=0,
                                        review_count=0)
                db.session.add(p)
            if p.status != "learned":
                p.status, p.completed_at = "learned", now
                p.review_count, p.next_review_at = 0, now + timedelta(days=REVIEW_DAYS[0])
        elif p is not None and p.status == "learned":
            p.status, p.completed_at, p.next_review_at = "learning", None, None
        try:
            db.session.commit()
            break
        except IntegrityError:
            db.session.rollback()
            if attempt:
                raise
    if learned:
        progress.record_activity(user_id)
    return {"word": get_word(user_id, word.id), "today": _today_summary(user_id)}


def _today_summary(user_id: int) -> dict:
    goal = progress.get_profile(user_id).daily_word_goal
    start, end = _today_bounds_utc()
    n = db.session.scalar(select(func.count(EnglishUserProgress.id)).where(
        EnglishUserProgress.user_id == user_id, EnglishUserProgress.item_type == "word",
        EnglishUserProgress.status == "learned", EnglishUserProgress.completed_at >= start,
        EnglishUserProgress.completed_at < end))
    return {"learned_today": n, "goal": goal, "completed": n >= goal}


def review_due(user_id: int, limit: int = 20) -> dict:
    now = utcnow_naive()
    base = [EnglishUserProgress.user_id == user_id, EnglishUserProgress.item_type == "word",
            EnglishUserProgress.status == "learned"]
    due_q = select(EnglishVocabulary).join(EnglishUserProgress, EnglishUserProgress.word_id == EnglishVocabulary.id) \
        .where(*base, EnglishUserProgress.next_review_at <= now)
    due_total = db.session.scalar(select(func.count()).select_from(due_q.subquery()))
    words = db.session.scalars(due_q.order_by(EnglishUserProgress.next_review_at, EnglishVocabulary.id)
                               .limit(limit)).all()
    learned_total = db.session.scalar(select(func.count(EnglishUserProgress.id)).where(*base))
    next_at = db.session.scalar(select(func.min(EnglishUserProgress.next_review_at)).where(
        *base, EnglishUserProgress.next_review_at > now))
    return {"due": due_total, "learned_total": learned_total, "next_review_at": ser(next_at),
            "words": with_user_state(user_id, words)}


def record_review(user_id: int, word_id, remembered) -> dict:
    if not isinstance(remembered, bool):
        raise ValidationError("'remembered' must be true or false.")
    word = _word_or_404(word_id)
    p = _progress(user_id, word.id)
    if p is None or p.status != "learned":
        raise ConflictError("Mark this word as learned before reviewing it.")
    now = utcnow_naive()
    prev = p.attempts or 0
    p.attempts = prev + 1
    p.score = round(((p.score or 0) * prev + (1.0 if remembered else 0.0)) / p.attempts, 3)
    p.review_count = (p.review_count or 0) + 1 if remembered else 0
    p.last_reviewed_at = now
    p.next_review_at = now + timedelta(days=REVIEW_DAYS[min(p.review_count, len(REVIEW_DAYS) - 1)])
    db.session.commit()
    progress.record_activity(user_id)
    return {"word": get_word(user_id, word.id), "review_count": p.review_count, "score": p.score}


# ---------------------------------------------------------------- shared content editing (admins only)

def is_admin() -> bool:
    from ..utils.current_user import get_current_user
    return getattr(get_current_user(), "role", None) == "admin"


def require_admin(message: str = "Only an administrator can change the shared word list.") -> None:
    """Shared English content (word list, grammar) is changed by administrators only."""
    if not is_admin():
        raise AppError(message, status=403, code="FORBIDDEN")


def _clean_entry(data: dict) -> dict:
    try:
        return validate_row(data)
    except RowError as exc:
        raise ValidationError(str(exc))


def create_word(data: dict) -> EnglishVocabulary:
    values = _clean_entry(data)
    exists = db.session.scalar(select(EnglishVocabulary.id).where(
        EnglishVocabulary.word_normalized == values["word_normalized"],
        EnglishVocabulary.part_of_speech == values["part_of_speech"]))
    if exists:
        raise ConflictError(f"'{values['word']}' ({values['part_of_speech']}) already exists (id {exists}).")
    word = EnglishVocabulary(**values, source="curated", is_reviewed=True)
    db.session.add(word)
    db.session.commit()
    return word


def update_word(word_id: int, data: dict) -> EnglishVocabulary:
    word = _word_or_404(word_id)
    if "is_reviewed" in data and not isinstance(data["is_reviewed"], bool):
        raise ValidationError("'is_reviewed' must be true or false.")
    merged = {**word.to_dict(), **data}
    values = _clean_entry(merged)
    clash = db.session.scalar(select(EnglishVocabulary.id).where(
        EnglishVocabulary.word_normalized == values["word_normalized"],
        EnglishVocabulary.part_of_speech == values["part_of_speech"], EnglishVocabulary.id != word.id))
    if clash:
        raise ConflictError(f"Another entry already uses '{values['word']}' ({values['part_of_speech']}).")
    for k, v in values.items():
        setattr(word, k, v)
    if "is_reviewed" in data:
        word.is_reviewed = data["is_reviewed"]
    db.session.commit()
    return word


def delete_word(word_id: int) -> None:
    """Refused while any learner has saved, learned or been quizzed on the word (their history would be lost)."""
    word = _word_or_404(word_id)
    used = (db.session.scalar(select(func.count(EnglishUserProgress.id)).where(EnglishUserProgress.word_id == word.id))
            or db.session.scalar(select(func.count(EnglishSavedWord.id)).where(EnglishSavedWord.word_id == word.id))
            or db.session.scalar(select(func.count(EnglishQuizQuestion.id)).where(EnglishQuizQuestion.word_id == word.id)))
    if used:
        raise ConflictError("This word is in learners' progress or saved lists, so it can't be deleted. "
                            "Edit it instead.")
    db.session.delete(word)
    db.session.commit()

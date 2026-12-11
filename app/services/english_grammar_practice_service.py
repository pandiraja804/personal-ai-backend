"""English Learning Assistant, stage 3: grammar practice (lesson practice, revision, quiz).

An attempt (english_quiz_attempts) records the questions served, in order; only those can be answered. Each
answer is one row in english_question_attempts (one per question per attempt, enforced by a unique constraint).

- lesson_practice: every active question of one lesson, in the lesson's order.
- revision:        questions whose latest answer from this learner was wrong, oldest mistake first.
- quiz:            a random selection, optionally limited to a category, lesson or level.

Answers are checked on the server and the correct answer is revealed only for questions already answered
(or, once the attempt is completed, for all of them). Answering and completing lock the attempt row, so two
requests for the same attempt run one after the other: a double submit gets 409, never a second row, and no
answer can be added after completion.

Completing lesson practice marks the lesson completed whatever the score (it can be practised again to improve
the best score). Grammar attempts are stored with quiz_type "grammar" so later stages' quizzes stay separate.
"""
from sqlalchemy import case, func, select
from sqlalchemy.exc import IntegrityError

from ..extensions import db
from ..models.base import ser
from ..models.english import (ATTEMPT_MODES, ATTEMPT_STATUSES, EnglishGrammarLesson, EnglishQuestionAttempt,
                              EnglishQuizAttempt, EnglishQuizQuestion, EnglishUserProgress)
from ..utils.datetime_utils import utcnow_naive
from ..utils.errors import AppError, ConflictError, NotFoundError, ValidationError
from . import english_grammar_content_service as content
from . import english_progress_service as progress
from .english_grammar_grading import clean_submission, is_correct

Attempt, Answer = EnglishQuizAttempt, EnglishQuestionAttempt
Question, Lesson = EnglishQuizQuestion, EnglishGrammarLesson

GRAMMAR_QUIZ_TYPE = "grammar"
START_FIELDS = {"lesson_practice": ("mode", "lesson_id"),
                "revision": ("mode", "lesson_id", "category_id", "limit"),
                "quiz": ("mode", "lesson_id", "category_id", "level", "limit")}
LIMITS = {"revision": (1, 20, 10), "quiz": (5, 20, 10)}  # min, max, default


# ---------------------------------------------------------------- presentation

def learner_question_dict(q: Question, number: int) -> dict:
    """What a learner sees before answering: never the answer or the explanation."""
    return {"number": number, "id": q.id, "type": q.type, "prompt": q.prompt, "options": q.options,
            "lesson_id": q.lesson_id, "is_reviewed": q.is_reviewed}


def _pct(part: int, whole: int) -> float | None:
    return round(part * 100 / whole, 1) if whole else None


def _answer_counts(attempt_ids: list[int]) -> dict[int, tuple[int, int]]:
    if not attempt_ids:
        return {}
    rows = db.session.execute(select(Answer.attempt_id, func.count(Answer.id),
                                     func.coalesce(func.sum(case((Answer.is_correct.is_(True), 1), else_=0)), 0))
                              .where(Answer.attempt_id.in_(attempt_ids)).group_by(Answer.attempt_id)).all()
    return {aid: (int(n), int(c)) for aid, n, c in rows}


def _lesson_titles(lesson_ids) -> dict[int, str]:
    ids = [i for i in set(lesson_ids) if i]
    if not ids:
        return {}
    return dict(db.session.execute(select(Lesson.id, Lesson.title).where(Lesson.id.in_(ids))).all())


def attempt_dict(a: Attempt, answered: int, correct: int, lesson_title: str | None) -> dict:
    return {"id": a.id, "mode": a.mode, "lesson_id": a.lesson_id, "lesson_title": lesson_title, "level": a.level,
            "status": a.status, "total": a.total, "answered": answered, "correct": correct,
            "incorrect": answered - correct, "score_pct": a.score_pct, "accuracy_pct": _pct(correct, answered),
            "started_at": ser(a.started_at), "completed_at": ser(a.completed_at)}


def _summary(a: Attempt) -> dict:
    answered, correct = _answer_counts([a.id]).get(a.id, (0, 0))
    return attempt_dict(a, answered, correct, _lesson_titles([a.lesson_id]).get(a.lesson_id))


# ---------------------------------------------------------------- start

def _limit(data: dict, mode: str) -> int:
    lo, hi, default = LIMITS[mode]
    value = data.get("limit", default)
    if isinstance(value, bool) or not isinstance(value, int) or not lo <= value <= hi:
        raise ValidationError(f"'limit' must be a whole number from {lo} to {hi}.")
    return value


def _random():
    return func.rand() if db.engine.dialect.name == "mysql" else func.random()


def _scope(q, data: dict):
    """Optional lesson / category filters shared by revision and quiz. Returns (query, lesson or None)."""
    lesson = None
    if data.get("lesson_id") is not None:
        lesson = content.lesson_or_404(content.positive_id(data["lesson_id"], "lesson_id"))
        q = q.where(Question.lesson_id == lesson.id)
    if data.get("category_id") is not None:
        cat = content.category_or_404(content.positive_id(data["category_id"], "category_id"))
        q = q.where(Lesson.category_id == cat.id)
    return q, lesson


def _pick_questions(user_id: int, mode: str, data: dict) -> tuple[list[Question], Lesson | None]:
    if mode == "lesson_practice":
        if data.get("lesson_id") is None:
            raise ValidationError("'lesson_id' is required for lesson practice.")
        lesson = content.lesson_or_404(content.positive_id(data["lesson_id"], "lesson_id"))
        questions = db.session.scalars(content.visible_questions().where(Question.lesson_id == lesson.id)
                                       .order_by(Question.order_index, Question.id)).all()
        if not questions:
            raise ConflictError("This lesson has no practice questions yet.")
        return questions, lesson

    limit = _limit(data, mode)
    if mode == "revision":
        latest = (select(Answer.question_id, Answer.is_correct, Answer.answered_at,
                         func.row_number().over(partition_by=Answer.question_id,
                                                order_by=(Answer.answered_at.desc(), Answer.id.desc())).label("rn"))
                  .where(Answer.user_id == user_id).subquery())
        q = (content.visible_questions().join(latest, latest.c.question_id == Question.id)
             .where(latest.c.rn == 1, latest.c.is_correct.is_(False)))
        q, lesson = _scope(q, data)
        questions = db.session.scalars(q.order_by(latest.c.answered_at, Question.id).limit(limit)).all()
        if not questions:
            raise AppError("No mistakes to revise: every question you got wrong has since been answered correctly.",
                           status=409, code="NOTHING_TO_REVISE")
        return questions, lesson

    q, lesson = _scope(content.visible_questions(), data)
    if data.get("level") is not None:
        q = q.where(Question.level == content.check_level(data["level"]))
    questions = db.session.scalars(q.order_by(_random()).limit(limit)).all()
    if not questions:
        raise ConflictError("No practice questions match this selection yet.")
    return questions, lesson


def start_practice(user_id: int, data: dict) -> dict:
    mode = data.get("mode")
    if mode not in ATTEMPT_MODES:
        raise ValidationError(f"'mode' must be one of: {', '.join(ATTEMPT_MODES)}.")
    unknown = sorted(set(data) - set(START_FIELDS[mode]))
    if unknown:
        raise ValidationError(f"Unknown field(s) for {mode}: {', '.join(unknown)}. "
                              f"Allowed: {', '.join(START_FIELDS[mode])}.")
    questions, lesson = _pick_questions(user_id, mode, data)
    level = data.get("level") or (lesson.level if lesson else progress.get_profile(user_id).level)
    attempt = Attempt(user_id=user_id, mode=mode, lesson_id=lesson.id if lesson else None,
                      quiz_type=GRAMMAR_QUIZ_TYPE, level=level, status="started",
                      question_ids=[q.id for q in questions], total=len(questions), correct=0)
    db.session.add(attempt)
    db.session.commit()
    return {**attempt_dict(attempt, 0, 0, lesson.title if lesson else None),
            "questions": [learner_question_dict(q, n) for n, q in enumerate(questions, 1)]}


# ---------------------------------------------------------------- answer / complete

def _attempt_or_404(user_id: int, attempt_id: int, lock: bool = False) -> Attempt:
    q = select(Attempt).where(Attempt.id == attempt_id, Attempt.user_id == user_id,
                              Attempt.quiz_type == GRAMMAR_QUIZ_TYPE)
    attempt = db.session.scalar(q.with_for_update() if lock else q)
    if attempt is None:  # someone else's attempt looks exactly like a missing one
        raise NotFoundError(f"Practice attempt {attempt_id} not found.")
    return attempt


def submit_answer(user_id: int, attempt_id: int, data: dict) -> dict:
    unknown = sorted(set(data) - {"question_id", "answer"})
    if unknown:
        raise ValidationError(f"Unknown field(s): {', '.join(unknown)}. Allowed: question_id, answer.")
    question_id = content.positive_id(data.get("question_id"), "question_id")
    attempt = _attempt_or_404(user_id, attempt_id, lock=True)
    if attempt.status != "started":
        raise AppError("This practice attempt is already completed.", status=409, code="ATTEMPT_COMPLETED")
    if question_id not in attempt.question_ids:
        raise ValidationError("This question is not part of this practice attempt.")
    if db.session.scalar(select(Answer.id).where(Answer.attempt_id == attempt.id, Answer.question_id == question_id)):
        raise AppError("This question has already been answered in this attempt.", status=409,
                       code="ALREADY_ANSWERED")
    question = db.session.get(Question, question_id)
    if question is None:
        raise NotFoundError("This question is no longer available.")
    given = clean_submission(question.type, question.options, data.get("answer"))
    correct = is_correct(question.type, question.answer, given)
    db.session.add(Answer(user_id=user_id, attempt_id=attempt.id, question_id=question.id, answer_given=given,
                          is_correct=correct))
    try:
        db.session.commit()
    except IntegrityError:  # backstop for the unique constraint; the row lock normally prevents this
        db.session.rollback()
        raise AppError("This question has already been answered in this attempt.", status=409,
                       code="ALREADY_ANSWERED")
    progress.record_activity(user_id)
    answered, right = _answer_counts([attempt.id]).get(attempt.id, (0, 0))
    return {"attempt_id": attempt.id, "question_id": question.id, "your_answer": given, "is_correct": correct,
            "correct_answer": question.answer, "explanation_en": question.explanation_en,
            "explanation_ta": question.explanation_ta, "answered": answered, "correct": right,
            "total": attempt.total}


def _record_lesson_completion(user_id: int, lesson_id: int, score: float, now) -> EnglishUserProgress:
    """Lesson completed (any score); keep the best score. Runs inside the completing transaction."""
    def locked():
        return db.session.scalar(select(EnglishUserProgress).where(
            EnglishUserProgress.user_id == user_id, EnglishUserProgress.lesson_id == lesson_id).with_for_update())

    p = locked()
    if p is None:
        try:
            with db.session.begin_nested():
                p = EnglishUserProgress(user_id=user_id, item_type="lesson", lesson_id=lesson_id, status="completed",
                                        attempts=0, review_count=0, completed_at=now)
                db.session.add(p)
        except IntegrityError:  # created by a parallel completion of another attempt on the same lesson
            p = locked()
    p.status = "completed"
    p.score = round(max(p.score or 0.0, score), 3)
    p.attempts = (p.attempts or 0) + 1
    p.last_reviewed_at = now
    p.completed_at = p.completed_at or now
    return p


def complete_attempt(user_id: int, attempt_id: int) -> dict:
    attempt = _attempt_or_404(user_id, attempt_id, lock=True)
    if attempt.status == "completed":  # a repeated request (double click, retry) gets the same result
        db.session.rollback()
        return _completed_result(user_id, attempt)
    answered, correct = _answer_counts([attempt.id]).get(attempt.id, (0, 0))
    if not answered:
        raise AppError("Answer at least one question before finishing.", status=409, code="NO_ANSWERS")
    now = utcnow_naive()
    attempt.status, attempt.completed_at = "completed", now
    attempt.correct = correct
    attempt.score_pct = _pct(correct, attempt.total) or 0.0
    if attempt.mode == "lesson_practice" and attempt.lesson_id is not None:
        _record_lesson_completion(user_id, attempt.lesson_id, correct / attempt.total if attempt.total else 0.0, now)
    db.session.commit()
    progress.record_activity(user_id)
    return _completed_result(user_id, attempt)


def _completed_result(user_id: int, attempt: Attempt) -> dict:
    result = _summary(attempt)
    if attempt.mode == "lesson_practice" and attempt.lesson_id is not None:
        result["lesson_progress"] = content.progress_dict(
            content.lesson_progress_rows(user_id, [attempt.lesson_id]).get(attempt.lesson_id))
    return result


# ---------------------------------------------------------------- history / details

def list_attempts(user_id: int, *, mode: str | None = None, lesson_id: int | None = None,
                  status: str | None = None, limit: int = 20, offset: int = 0) -> tuple[list[dict], int]:
    q = select(Attempt).where(Attempt.user_id == user_id, Attempt.quiz_type == GRAMMAR_QUIZ_TYPE)
    if mode is not None:
        if mode not in ATTEMPT_MODES:
            raise ValidationError(f"'mode' must be one of: {', '.join(ATTEMPT_MODES)}.")
        q = q.where(Attempt.mode == mode)
    if status is not None:
        if status not in ATTEMPT_STATUSES:
            raise ValidationError(f"'status' must be one of: {', '.join(ATTEMPT_STATUSES)}.")
        q = q.where(Attempt.status == status)
    if lesson_id is not None:
        q = q.where(Attempt.lesson_id == lesson_id)
    total = db.session.scalar(select(func.count()).select_from(q.subquery()))
    attempts = db.session.scalars(q.order_by(Attempt.started_at.desc(), Attempt.id.desc())
                                  .limit(limit).offset(offset)).all()
    counts = _answer_counts([a.id for a in attempts])
    titles = _lesson_titles(a.lesson_id for a in attempts)
    return [attempt_dict(a, *counts.get(a.id, (0, 0)), titles.get(a.lesson_id)) for a in attempts], total


def get_attempt(user_id: int, attempt_id: int) -> dict:
    attempt = _attempt_or_404(user_id, attempt_id)
    questions = {q.id: q for q in db.session.scalars(select(Question).where(Question.id.in_(attempt.question_ids)))}
    answers = {r.question_id: r for r in db.session.scalars(select(Answer).where(Answer.attempt_id == attempt.id))}
    items = []
    for number, qid in enumerate(attempt.question_ids, 1):
        q, r = questions.get(qid), answers.get(qid)
        if q is None:
            items.append({"number": number, "id": qid, "removed": True})
            continue
        d = learner_question_dict(q, number)
        d.update({"your_answer": r.answer_given if r else None, "is_correct": r.is_correct if r else None,
                  "answered_at": ser(r.answered_at) if r else None})
        if r is not None or attempt.status == "completed":
            d.update({"correct_answer": q.answer, "explanation_en": q.explanation_en,
                      "explanation_ta": q.explanation_ta})
        items.append(d)
    return {**_summary(attempt), "questions": items}

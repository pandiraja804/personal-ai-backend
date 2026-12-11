"""English Learning Assistant, stage 3: grammar progress for the signed-in learner.

Totals count content a learner can see (active lessons in active categories, their active questions).
Answer counts come from english_question_attempts (every answer the learner has given to a grammar question,
in any mode); a lesson is completed once its lesson practice has been finished at least once.

- completed / pending lessons: lesson progress rows with status "completed" / the remaining visible lessons
- questions attempted: distinct questions answered at least once
- accuracy: correct answers / all answers, as a percentage (None before the first answer)
"""
from sqlalchemy import case, func, select

from ..extensions import db
from ..models.base import ser
from ..models.english import (EnglishGrammarCategory, EnglishGrammarLesson, EnglishQuestionAttempt,
                              EnglishQuizAttempt, EnglishQuizQuestion)
from . import english_grammar_content_service as content
from .english_grammar_practice_service import GRAMMAR_QUIZ_TYPE

Category, Lesson, Question, Answer = (EnglishGrammarCategory, EnglishGrammarLesson, EnglishQuizQuestion,
                                      EnglishQuestionAttempt)
_CORRECT = func.coalesce(func.sum(case((Answer.is_correct.is_(True), 1), else_=0)), 0)


def _pct(part: int, whole: int) -> float | None:
    return round(part * 100 / whole, 1) if whole else None


def _answers(user_id: int):
    """This learner's answers to grammar questions (questions that belong to a lesson)."""
    return (select(Answer).join(Question, Question.id == Answer.question_id)
            .where(Answer.user_id == user_id, Question.lesson_id.is_not(None)))


def _completed_visible(user_id: int) -> int:
    return content.count_rows(content.visible_lessons().where(Lesson.id.in_(content.completed_lesson_ids(user_id))))


def summary(user_id: int) -> dict:
    answers = _answers(user_id).subquery()
    attempted, total_answers, correct = db.session.execute(select(
        func.count(func.distinct(answers.c.question_id)), func.count(answers.c.id),
        func.coalesce(func.sum(case((answers.c.is_correct.is_(True), 1), else_=0)), 0))).one()
    lessons_total = content.count_rows(content.visible_lessons())
    completed = _completed_visible(user_id)
    attempts_done = db.session.scalar(select(func.count(EnglishQuizAttempt.id)).where(
        EnglishQuizAttempt.user_id == user_id, EnglishQuizAttempt.quiz_type == GRAMMAR_QUIZ_TYPE,
        EnglishQuizAttempt.status == "completed"))
    correct, total_answers = int(correct), int(total_answers)
    return {
        "categories": db.session.scalar(select(func.count(Category.id)).where(Category.is_active.is_(True))),
        "lessons": {"total": lessons_total, "completed": completed, "pending": lessons_total - completed},
        "questions": {"total": content.count_rows(content.visible_questions()), "attempted": int(attempted)},
        "answers": {"total": total_answers, "correct": correct, "incorrect": total_answers - correct,
                    "accuracy_pct": _pct(correct, total_answers)},
        "attempts_completed": attempts_done,
    }


def lessons(user_id: int, *, category_id: int | None = None, level: str | None = None) -> list[dict]:
    q = content.visible_lessons()
    if category_id is not None:
        q = q.where(Lesson.category_id == content.category_or_404(category_id).id)
    if level is not None:
        q = q.where(Lesson.level == content.check_level(level))
    rows = db.session.scalars(q.order_by(Category.order_index, Category.id, content.LEVEL_RANK, Lesson.order_index,
                                         Lesson.id)).all()
    ids = [x.id for x in rows]
    totals, prog = content.active_question_counts(ids), content.lesson_progress_rows(user_id, ids)
    stats = {}
    if ids:
        stats = {lid: (int(n_q), int(n), int(c), last) for lid, n_q, n, c, last in db.session.execute(
            select(Question.lesson_id, func.count(func.distinct(Answer.question_id)), func.count(Answer.id), _CORRECT,
                   func.max(Answer.answered_at))
            .join(Question, Question.id == Answer.question_id)
            .where(Answer.user_id == user_id, Question.lesson_id.in_(ids)).group_by(Question.lesson_id))}
    out = []
    for x in rows:
        p = prog.get(x.id)
        attempted, n, correct, last = stats.get(x.id, (0, 0, 0, None))
        status = "completed" if p and p.status == "completed" else ("in_progress" if n else "not_started")
        out.append({"lesson_id": x.id, "slug": x.slug, "title": x.title, "category_id": x.category_id,
                    "level": x.level, "status": status, "best_score": p.score if p else None,
                    "attempts": p.attempts if p else 0, "completed_at": ser(p.completed_at) if p else None,
                    "last_practised_at": ser(last), "questions_total": totals.get(x.id, 0),
                    "questions_attempted": attempted, "answers": n, "correct": correct, "incorrect": n - correct,
                    "accuracy_pct": _pct(correct, n)})
    return out


def categories(user_id: int) -> list[dict]:
    cats = db.session.scalars(select(Category).where(Category.is_active.is_(True))
                              .order_by(Category.order_index, Category.id)).all()
    ids = [c.id for c in cats]
    if not ids:
        return []
    lessons_total = dict(db.session.execute(content.visible_lessons().with_only_columns(
        Lesson.category_id, func.count(Lesson.id)).where(Lesson.category_id.in_(ids))
        .group_by(Lesson.category_id)).all())
    completed = dict(db.session.execute(content.visible_lessons().with_only_columns(
        Lesson.category_id, func.count(Lesson.id)).where(Lesson.category_id.in_(ids),
                                                         Lesson.id.in_(content.completed_lesson_ids(user_id)))
        .group_by(Lesson.category_id)).all())
    stats = {cid: (int(n), int(c)) for cid, n, c in db.session.execute(
        select(Lesson.category_id, func.count(Answer.id), _CORRECT)
        .join(Question, Question.id == Answer.question_id).join(Lesson, Lesson.id == Question.lesson_id)
        .where(Answer.user_id == user_id, Lesson.category_id.in_(ids)).group_by(Lesson.category_id))}
    out = []
    for c in cats:
        n, correct = stats.get(c.id, (0, 0))
        total, done = lessons_total.get(c.id, 0), completed.get(c.id, 0)
        out.append({"category_id": c.id, "slug": c.slug, "name": c.name, "name_ta": c.name_ta,
                    "lessons_total": total, "lessons_completed": done, "lessons_pending": total - done,
                    "answers": n, "correct": correct, "incorrect": n - correct, "accuracy_pct": _pct(correct, n)})
    return out

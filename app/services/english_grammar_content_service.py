"""English Learning Assistant, stage 3: grammar content (categories, lessons and their practice questions).

All of it is shared by every learner; only administrators change it (the routes check the role). Learners see
active content only (an active lesson in an active category) and never see a question's answer here: they
get questions through practice (english_grammar_practice_service), answers hidden until they answer.

Removing content that learners already have history on is refused, because their progress or answers would be
lost with it; retire it with is_active=false instead.
"""
import hashlib
import re
import unicodedata

from sqlalchemy import case, func, or_, select

from ..extensions import db
from ..models.base import ser
from ..models.english import (LEVELS, EnglishGrammarCategory, EnglishGrammarLesson, EnglishQuestionAttempt,
                              EnglishQuizAttempt, EnglishQuizQuestion, EnglishUserProgress)
from ..utils.errors import ConflictError, NotFoundError, ValidationError
from ..utils.validators import optional_str, required_str
from .english_grammar_grading import GRAMMAR_QUESTION_TYPES, clean_definition, squash

Category, Lesson, Question = EnglishGrammarCategory, EnglishGrammarLesson, EnglishQuizQuestion

SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
MAX_ORDER = 100_000
MAX_TEXT = 20_000
FORM_KINDS = ("positive", "negative", "question")
LESSON_STATUSES = ("completed", "pending")
LEVEL_RANK = case({lvl: i for i, lvl in enumerate(LEVELS)}, value=Lesson.level)

CATEGORY_FIELDS = ("slug", "name", "name_ta", "description_en", "description_ta", "icon", "order_index", "is_active")
LESSON_FIELDS = ("category_id", "slug", "title", "level", "order_index", "summary", "explanation_en",
                 "explanation_ta", "examples", "real_life_usage", "common_mistakes", "rules", "forms", "is_active",
                 "is_reviewed")
QUESTION_FIELDS = ("lesson_id", "type", "prompt", "options", "answer", "explanation_en", "explanation_ta", "level",
                   "topic", "order_index", "is_active", "is_reviewed")


# ---------------------------------------------------------------- validation helpers

def positive_id(value, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValidationError(f"'{field}' must be a positive whole number.")
    return value


def _reject_unknown(data: dict, allowed: tuple, updating: bool) -> None:
    unknown = sorted(set(data) - set(allowed))
    if unknown:
        raise ValidationError(f"Unknown field(s): {', '.join(unknown)}. Allowed: {', '.join(allowed)}.")
    if updating and not data:
        raise ValidationError(f"Nothing to update. Allowed fields: {', '.join(allowed)}.")


def _bool(src: dict, field: str, default: bool) -> bool:
    value = src.get(field)
    if value is None:
        return default
    if not isinstance(value, bool):
        raise ValidationError(f"'{field}' must be true or false.")
    return value


def _order(src: dict, field: str = "order_index") -> int | None:
    value = src.get(field)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= MAX_ORDER:
        raise ValidationError(f"'{field}' must be a whole number from 0 to {MAX_ORDER}.")
    return value


def check_level(value, field: str = "level") -> str:
    if value not in LEVELS:
        raise ValidationError(f"'{field}' must be one of: {', '.join(LEVELS)}.")
    return value


def _slug(value, source: str) -> str:
    """The given slug (checked), or one made from the English name / title ("Simple Present" -> "simple-present")."""
    if value is not None:
        if not isinstance(value, str) or not SLUG_RE.match(value.strip()) or len(value.strip()) > 100:
            raise ValidationError("'slug' must be lowercase letters, digits and single hyphens (at most 100).")
        return value.strip()
    ascii_text = unicodedata.normalize("NFKD", source).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_text.lower()).strip("-")[:100].strip("-")
    if not slug:
        raise ValidationError("'slug' is required when the name has no English letters or digits.")
    return slug


def _entries(value, field: str, keys: tuple, required: tuple, max_items: int = 50) -> list | None:
    """A list of objects with known text keys, e.g. rules: [{"rule_en", "rule_ta", "structure"}]."""
    if value is None:
        return None
    if not isinstance(value, list) or len(value) > max_items:
        raise ValidationError(f"'{field}' must be a list of at most {max_items} items.")
    out = []
    for i, item in enumerate(value, 1):
        where = f"'{field}' item {i}"
        if not isinstance(item, dict):
            raise ValidationError(f"{where} must be an object with: {', '.join(keys)}.")
        extra = sorted(set(item) - set(keys))
        if extra:
            raise ValidationError(f"{where} has unknown key(s): {', '.join(extra)}. Allowed: {', '.join(keys)}.")
        clean = {}
        for k in keys:
            v = item.get(k)
            if v is None or (isinstance(v, str) and not v.strip()):
                if k in required:
                    raise ValidationError(f"{where} needs '{k}'.")
                continue
            if not isinstance(v, str):
                raise ValidationError(f"{where}: '{k}' must be text.")
            if len(v.strip()) > 2000:
                raise ValidationError(f"{where}: '{k}' must be at most 2000 characters.")
            clean[k] = v.strip()
        out.append(clean)
    return out or None


def _strings(value, field: str, max_items: int = 30) -> list | None:
    if value is None:
        return None
    if (not isinstance(value, list) or len(value) > max_items
            or not all(isinstance(s, str) and s.strip() and len(s) <= 2000 for s in value)):
        raise ValidationError(f"'{field}' must be a list of at most {max_items} non-empty texts.")
    return [s.strip() for s in value] or None


def _forms(value) -> dict | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValidationError(f"'forms' must be an object with any of: {', '.join(FORM_KINDS)}.")
    extra = sorted(set(value) - set(FORM_KINDS))
    if extra:
        raise ValidationError(f"'forms' has unknown key(s): {', '.join(extra)}. Allowed: {', '.join(FORM_KINDS)}.")
    out = {k: _entries(value[k], f"forms.{k}", ("structure", "en", "ta"), ("en",), 20) for k in FORM_KINDS
           if k in value}
    out = {k: v for k, v in out.items() if v}
    return out or None


def _long_text(src: dict, field: str, required: bool = False) -> str | None:
    return required_str(src, field, MAX_TEXT) if required else optional_str(src, field, MAX_TEXT)


# ---------------------------------------------------------------- shared queries

def visible_lessons():
    """Lessons a learner can see: active, in an active category."""
    return select(Lesson).join(Category, Category.id == Lesson.category_id).where(
        Lesson.is_active.is_(True), Category.is_active.is_(True))


def visible_questions():
    """Practice questions a learner can be served: active grammar questions of visible lessons."""
    return (select(Question).join(Lesson, Lesson.id == Question.lesson_id)
            .join(Category, Category.id == Lesson.category_id)
            .where(Question.is_active.is_(True), Question.type.in_(GRAMMAR_QUESTION_TYPES),
                   Lesson.is_active.is_(True), Category.is_active.is_(True)))


def count_rows(stmt) -> int:
    return db.session.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0


def lesson_progress_rows(user_id: int, lesson_ids: list[int]) -> dict[int, EnglishUserProgress]:
    if not lesson_ids:
        return {}
    return {p.lesson_id: p for p in db.session.scalars(select(EnglishUserProgress).where(
        EnglishUserProgress.user_id == user_id, EnglishUserProgress.item_type == "lesson",
        EnglishUserProgress.lesson_id.in_(lesson_ids)))}


def active_question_counts(lesson_ids: list[int]) -> dict[int, int]:
    if not lesson_ids:
        return {}
    return dict(db.session.execute(select(Question.lesson_id, func.count(Question.id)).where(
        Question.lesson_id.in_(lesson_ids), Question.is_active.is_(True),
        Question.type.in_(GRAMMAR_QUESTION_TYPES)).group_by(Question.lesson_id)).all())


def completed_lesson_ids(user_id: int):
    return select(EnglishUserProgress.lesson_id).where(
        EnglishUserProgress.user_id == user_id, EnglishUserProgress.item_type == "lesson",
        EnglishUserProgress.status == "completed", EnglishUserProgress.lesson_id.is_not(None))


# ---------------------------------------------------------------- categories

def category_dict(c: Category) -> dict:
    return {"id": c.id, "slug": c.slug, "name": c.name, "name_ta": c.name_ta, "description_en": c.description_en,
            "description_ta": c.description_ta, "icon": c.icon, "order_index": c.order_index,
            "is_active": c.is_active, "created_at": ser(c.created_at), "updated_at": ser(c.updated_at)}


def category_or_404(category_id: int, include_inactive: bool = False) -> Category:
    c = db.session.get(Category, category_id)
    if c is None or (not include_inactive and not c.is_active):
        raise NotFoundError(f"Grammar category {category_id} not found.")
    return c


def _with_counts(user_id: int, cats: list[Category], include_inactive: bool) -> list[dict]:
    ids = [c.id for c in cats]
    lesson_q = select(Lesson.category_id, func.count(Lesson.id)).where(Lesson.category_id.in_(ids))
    if not include_inactive:
        lesson_q = lesson_q.where(Lesson.is_active.is_(True))
    lessons = dict(db.session.execute(lesson_q.group_by(Lesson.category_id)).all()) if ids else {}
    done = dict(db.session.execute(select(Lesson.category_id, func.count(Lesson.id)).where(
        Lesson.category_id.in_(ids), Lesson.is_active.is_(True), Lesson.id.in_(completed_lesson_ids(user_id)))
        .group_by(Lesson.category_id)).all()) if ids else {}
    return [{**category_dict(c), "lesson_count": lessons.get(c.id, 0), "completed_lessons": done.get(c.id, 0)}
            for c in cats]


def list_categories(user_id: int, include_inactive: bool = False) -> list[dict]:
    q = select(Category)
    if not include_inactive:
        q = q.where(Category.is_active.is_(True))
    cats = db.session.scalars(q.order_by(Category.order_index, Category.id)).all()
    return _with_counts(user_id, cats, include_inactive)


def get_category(user_id: int, category_id: int, include_inactive: bool = False) -> dict:
    return _with_counts(user_id, [category_or_404(category_id, include_inactive)], include_inactive)[0]


def _category_values(data: dict, current: Category | None) -> dict:
    _reject_unknown(data, CATEGORY_FIELDS, updating=current is not None)
    src = {f: getattr(current, f) for f in CATEGORY_FIELDS} if current else {}
    src.update(data)
    values = {"name": required_str(src, "name", 100), "name_ta": required_str(src, "name_ta", 200),
              "description_en": _long_text(src, "description_en"),
              "description_ta": _long_text(src, "description_ta"), "icon": optional_str(src, "icon", 40),
              "order_index": _order(src) or 0, "is_active": _bool(src, "is_active", True)}
    values["slug"] = _slug(src.get("slug"), values["name"])
    clash = db.session.scalar(select(Category).where(
        or_(Category.slug == values["slug"], func.lower(Category.name) == values["name"].lower()),
        Category.id != (current.id if current else 0)).limit(1))
    if clash:
        what = "slug" if clash.slug == values["slug"] else "name"
        raise ConflictError(f"A grammar category with this {what} already exists (id {clash.id}).")
    return values


def create_category(user_id: int, data: dict) -> dict:
    c = Category(**_category_values(data, None))
    db.session.add(c)
    db.session.commit()
    return get_category(user_id, c.id, include_inactive=True)


def update_category(user_id: int, category_id: int, data: dict) -> dict:
    c = category_or_404(category_id, include_inactive=True)
    for k, v in _category_values(data, c).items():
        setattr(c, k, v)
    db.session.commit()
    return get_category(user_id, c.id, include_inactive=True)


def delete_category(category_id: int) -> None:
    c = category_or_404(category_id, include_inactive=True)
    lessons = db.session.scalar(select(func.count(Lesson.id)).where(Lesson.category_id == c.id))
    if lessons:
        raise ConflictError(f"This category has {lessons} lesson(s). Move or delete them first, or set "
                            "is_active to false to hide the category.")
    db.session.delete(c)
    db.session.commit()


# ---------------------------------------------------------------- lessons

def lesson_or_404(lesson_id: int, include_inactive: bool = False) -> Lesson:
    if include_inactive:
        lesson = db.session.get(Lesson, lesson_id)
    else:
        lesson = db.session.scalar(visible_lessons().where(Lesson.id == lesson_id))
    if lesson is None:
        raise NotFoundError(f"Grammar lesson {lesson_id} not found.")
    return lesson


def progress_dict(p: EnglishUserProgress | None) -> dict:
    return {"status": "completed" if p and p.status == "completed" else "pending",
            "best_score": p.score if p else None, "attempts": p.attempts if p else 0,
            "completed_at": ser(p.completed_at) if p else None,
            "last_practised_at": ser(p.last_reviewed_at) if p else None}


def lesson_summary_dict(lesson: Lesson, question_count: int, p: EnglishUserProgress | None) -> dict:
    return {"id": lesson.id, "slug": lesson.slug, "category_id": lesson.category_id, "level": lesson.level,
            "order_index": lesson.order_index, "title": lesson.title, "summary": lesson.summary,
            "is_reviewed": lesson.is_reviewed, "is_active": lesson.is_active, "question_count": question_count,
            "progress": progress_dict(p)}


def lesson_dict(user_id: int, lesson: Lesson) -> dict:
    c = db.session.get(Category, lesson.category_id)
    d = lesson_summary_dict(lesson, active_question_counts([lesson.id]).get(lesson.id, 0),
                            lesson_progress_rows(user_id, [lesson.id]).get(lesson.id))
    d.update({"category": {"id": c.id, "slug": c.slug, "name": c.name, "name_ta": c.name_ta},
              "explanation_en": lesson.explanation_en, "explanation_ta": lesson.explanation_ta,
              "rules": lesson.rules or [], "forms": lesson.forms or {}, "examples": lesson.examples or [],
              "common_mistakes": lesson.common_mistakes or [], "real_life_usage": lesson.real_life_usage or [],
              "created_at": ser(lesson.created_at), "updated_at": ser(lesson.updated_at)})
    return d


def list_lessons(user_id: int, *, category_id: int | None = None, level: str | None = None,
                 status: str | None = None, limit: int = 50, offset: int = 0,
                 include_inactive: bool = False) -> tuple[list[dict], int]:
    q = (select(Lesson).join(Category, Category.id == Lesson.category_id) if include_inactive
         else visible_lessons())
    if category_id is not None:
        q = q.where(Lesson.category_id == category_id)
    if level is not None:
        q = q.where(Lesson.level == check_level(level))
    if status is not None:
        if status not in LESSON_STATUSES:
            raise ValidationError(f"'status' must be one of: {', '.join(LESSON_STATUSES)}.")
        done = Lesson.id.in_(completed_lesson_ids(user_id))
        q = q.where(done if status == "completed" else ~done)
    total = count_rows(q)
    lessons = db.session.scalars(q.order_by(Category.order_index, Category.id, LEVEL_RANK, Lesson.order_index,
                                            Lesson.id).limit(limit).offset(offset)).all()
    ids = [x.id for x in lessons]
    counts, prog = active_question_counts(ids), lesson_progress_rows(user_id, ids)
    return [lesson_summary_dict(x, counts.get(x.id, 0), prog.get(x.id)) for x in lessons], total


def get_lesson(user_id: int, lesson_id: int, include_inactive: bool = False) -> dict:
    return lesson_dict(user_id, lesson_or_404(lesson_id, include_inactive))


def _lesson_values(data: dict, current: Lesson | None) -> dict:
    _reject_unknown(data, LESSON_FIELDS, updating=current is not None)
    src = {f: getattr(current, f) for f in LESSON_FIELDS} if current else {}
    src.update(data)
    if src.get("category_id") is None:
        raise ValidationError("'category_id' is required.")
    category_or_404(positive_id(src["category_id"], "category_id"), include_inactive=True)
    values = {"category_id": src["category_id"], "title": required_str(src, "title", 200),
              "level": check_level(src.get("level")), "order_index": _order(src) or 0,
              "summary": _long_text(src, "summary"),
              "explanation_en": _long_text(src, "explanation_en", required=True),
              "explanation_ta": _long_text(src, "explanation_ta", required=True),
              "rules": _entries(src.get("rules"), "rules", ("rule_en", "rule_ta", "structure"), ("rule_en",)),
              "forms": _forms(src.get("forms")),
              "examples": _entries(src.get("examples"), "examples", ("en", "ta", "note"), ("en",)),
              "common_mistakes": _entries(src.get("common_mistakes"), "common_mistakes",
                                          ("wrong", "right", "why", "why_ta"), ("wrong", "right")),
              "real_life_usage": _strings(src.get("real_life_usage"), "real_life_usage"),
              "is_active": _bool(src, "is_active", True), "is_reviewed": _bool(src, "is_reviewed", False)}
    values["slug"] = _slug(src.get("slug"), values["title"])
    clash = db.session.scalar(select(Lesson.id).where(Lesson.slug == values["slug"],
                                                      Lesson.id != (current.id if current else 0)))
    if clash:
        raise ConflictError(f"A grammar lesson with this slug already exists (id {clash}).")
    return values


def create_lesson(user_id: int, data: dict) -> dict:
    lesson = Lesson(**_lesson_values(data, None))
    db.session.add(lesson)
    db.session.commit()
    return lesson_dict(user_id, lesson)


def update_lesson(user_id: int, lesson_id: int, data: dict) -> dict:
    lesson = lesson_or_404(lesson_id, include_inactive=True)
    for k, v in _lesson_values(data, lesson).items():
        setattr(lesson, k, v)
    db.session.commit()
    return lesson_dict(user_id, lesson)


def delete_lesson(lesson_id: int) -> None:
    lesson = lesson_or_404(lesson_id, include_inactive=True)
    questions = db.session.scalar(select(func.count(Question.id)).where(Question.lesson_id == lesson.id))
    if questions:
        raise ConflictError(f"This lesson has {questions} practice question(s). Delete or move them first, or set "
                            "is_active to false to hide the lesson.")
    history = (db.session.scalar(select(func.count(EnglishUserProgress.id)).where(
        EnglishUserProgress.lesson_id == lesson.id))
        or db.session.scalar(select(func.count(EnglishQuizAttempt.id)).where(
            EnglishQuizAttempt.lesson_id == lesson.id)))
    if history:
        raise ConflictError("Learners have progress on this lesson, so it can't be deleted. Set is_active to false "
                            "to hide it instead.")
    db.session.delete(lesson)
    db.session.commit()


# ---------------------------------------------------------------- questions (administrators: includes answers)

def question_dict(q: Question) -> dict:
    return {"id": q.id, "lesson_id": q.lesson_id, "type": q.type, "level": q.level, "topic": q.topic,
            "order_index": q.order_index, "prompt": q.prompt, "options": q.options, "answer": q.answer,
            "explanation_en": q.explanation_en, "explanation_ta": q.explanation_ta, "source": q.source,
            "is_active": q.is_active, "is_reviewed": q.is_reviewed, "created_at": ser(q.created_at),
            "updated_at": ser(q.updated_at)}


def question_or_404(question_id: int) -> Question:
    q = db.session.get(Question, question_id)
    if q is None or q.lesson_id is None or q.type not in GRAMMAR_QUESTION_TYPES:
        raise NotFoundError(f"Grammar question {question_id} not found.")
    return q


def fingerprint(qtype: str, prompt: str) -> str:
    """Same type + same prompt (ignoring case and spacing) = the same question."""
    return hashlib.sha256(f"{qtype}|{squash(prompt).casefold()}".encode()).hexdigest()


def _question_values(data: dict, current: Question | None) -> dict:
    _reject_unknown(data, QUESTION_FIELDS, updating=current is not None)
    src = {f: getattr(current, f) for f in QUESTION_FIELDS} if current else {}
    src.update(data)
    if src.get("lesson_id") is None:
        raise ValidationError("'lesson_id' is required.")
    lesson = lesson_or_404(positive_id(src["lesson_id"], "lesson_id"), include_inactive=True)
    if src.get("type") not in GRAMMAR_QUESTION_TYPES:
        raise ValidationError(f"'type' must be one of: {', '.join(GRAMMAR_QUESTION_TYPES)}.")
    prompt = required_str(src, "prompt", 1000)
    if "answer" not in src or src["answer"] is None:
        raise ValidationError("'answer' is required.")
    options, answer = clean_definition(src["type"], prompt, src.get("options"), src["answer"])
    values = {"lesson_id": lesson.id, "type": src["type"], "prompt": prompt, "options": options, "answer": answer,
              "explanation_en": optional_str(src, "explanation_en", 5000),
              "explanation_ta": optional_str(src, "explanation_ta", 5000),
              "level": check_level(src.get("level") or lesson.level),
              "topic": optional_str(src, "topic", 100) or db.session.get(Category, lesson.category_id).slug,
              "order_index": _order(src), "is_active": _bool(src, "is_active", True),
              "is_reviewed": _bool(src, "is_reviewed", False), "fingerprint": fingerprint(src["type"], prompt)}
    clash = db.session.scalar(select(Question.id).where(Question.fingerprint == values["fingerprint"],
                                                        Question.id != (current.id if current else 0)))
    if clash:
        raise ConflictError(f"The same question already exists (id {clash}).")
    return values


def _lock_lesson(lesson_id: int) -> Lesson:
    """Serialises changes to a lesson's question order (create at the end, reorder)."""
    lesson = db.session.scalar(select(Lesson).where(Lesson.id == lesson_id).with_for_update())
    if lesson is None:
        raise NotFoundError(f"Grammar lesson {lesson_id} not found.")
    return lesson


def _next_position(lesson_id: int) -> int:
    return (db.session.scalar(select(func.max(Question.order_index)).where(Question.lesson_id == lesson_id)) or 0) + 1


def create_question(data: dict) -> dict:
    values = _question_values(data, None)
    _lock_lesson(values["lesson_id"])
    if values["order_index"] is None:
        values["order_index"] = _next_position(values["lesson_id"])
    q = Question(**values, source="curated")
    db.session.add(q)
    db.session.commit()
    return question_dict(q)


def update_question(question_id: int, data: dict) -> dict:
    q = question_or_404(question_id)
    values = _question_values(data, q)
    if values["order_index"] is None:
        values["order_index"] = q.order_index
    if values["lesson_id"] != q.lesson_id:
        _lock_lesson(values["lesson_id"])
        if "order_index" not in data:
            values["order_index"] = _next_position(values["lesson_id"])
    for k, v in values.items():
        setattr(q, k, v)
    db.session.commit()
    return question_dict(q)


def delete_question(question_id: int) -> None:
    q = question_or_404(question_id)
    answered = db.session.scalar(select(func.count(EnglishQuestionAttempt.id)).where(
        EnglishQuestionAttempt.question_id == q.id))
    if answered:
        raise ConflictError("Learners have answered this question, so it can't be deleted (their answers would be "
                            "lost). Set is_active to false to retire it instead.")
    db.session.delete(q)
    db.session.commit()


def list_lesson_questions(lesson_id: int) -> list[dict]:
    lesson = lesson_or_404(lesson_id, include_inactive=True)
    return [question_dict(q) for q in db.session.scalars(select(Question).where(
        Question.lesson_id == lesson.id).order_by(Question.order_index, Question.id))]


def list_category_questions(category_id: int, *, qtype: str | None = None, level: str | None = None,
                            limit: int = 50, offset: int = 0) -> tuple[list[dict], int]:
    c = category_or_404(category_id, include_inactive=True)
    q = select(Question).join(Lesson, Lesson.id == Question.lesson_id).where(Lesson.category_id == c.id)
    if qtype is not None:
        if qtype not in GRAMMAR_QUESTION_TYPES:
            raise ValidationError(f"'type' must be one of: {', '.join(GRAMMAR_QUESTION_TYPES)}.")
        q = q.where(Question.type == qtype)
    if level is not None:
        q = q.where(Question.level == check_level(level))
    total = count_rows(q)
    rows = db.session.scalars(q.order_by(LEVEL_RANK, Lesson.order_index, Lesson.id, Question.order_index,
                                         Question.id).limit(limit).offset(offset)).all()
    return [question_dict(x) for x in rows], total


def reorder_questions(lesson_id: int, question_ids) -> list[dict]:
    """Set a lesson's question order. The list must name every question of the lesson exactly once."""
    if (not isinstance(question_ids, list) or not question_ids
            or any(isinstance(i, bool) or not isinstance(i, int) for i in question_ids)):
        raise ValidationError("'question_ids' must be a non-empty list of question ids.")
    if len(set(question_ids)) != len(question_ids):
        raise ValidationError("'question_ids' lists the same question more than once.")
    lesson = _lock_lesson(lesson_id)
    questions = {q.id: q for q in db.session.scalars(select(Question).where(Question.lesson_id == lesson.id))}
    missing, unexpected = sorted(set(questions) - set(question_ids)), sorted(set(question_ids) - set(questions))
    if missing or unexpected:
        db.session.rollback()
        raise ValidationError("'question_ids' must list every question of this lesson exactly once.",
                              {"missing": missing, "not_in_lesson": unexpected})
    for position, qid in enumerate(question_ids, 1):
        questions[qid].order_index = position
    db.session.commit()
    return list_lesson_questions(lesson.id)

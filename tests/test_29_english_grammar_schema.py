"""English Learning Assistant, stage 3 phase 1: grammar schema (models, constraints, cascades) and the
d9e3b7a1c5f2 migration (upgrade / downgrade round trip and its data-safety guards)."""
import pytest
from sqlalchemy import delete, inspect, text
from sqlalchemy.exc import IntegrityError

from app.extensions import db
from app.models import (EnglishGrammarCategory, EnglishGrammarLesson, EnglishQuestionAttempt, EnglishQuizAttempt,
                        EnglishQuizQuestion, EnglishUserProgress, User)

STAGE1, STAGE3 = "a1e5c7b9d2f4", "d9e3b7a1c5f2"
HEAD = "b6c2e4f8a1d3"  # latest revision (english daily goal options), built on STAGE3


@pytest.fixture
def user(ctx):
    u = User(id=1, name="One")
    db.session.add(u)
    db.session.commit()
    return u


def category(slug="tenses", **kw):
    return EnglishGrammarCategory(slug=slug, name=kw.pop("name", "Tenses"), name_ta=kw.pop("name_ta", "காலங்கள்"), **kw)


def lesson(cat, slug="simple-present", **kw):
    return EnglishGrammarLesson(slug=slug, category_id=cat.id, level=kw.pop("level", "beginner"), title="Simple Present",
                                explanation_en="Habits and facts.", explanation_ta="பழக்கங்கள், உண்மைகள்.", **kw)


def question(les=None, qtype="multiple_choice", **kw):
    return EnglishQuizQuestion(type=qtype, level="beginner", lesson_id=les.id if les else None,
                               prompt=kw.pop("prompt", "She ___ to work."), options=kw.pop("options", ["go", "goes"]),
                               answer=kw.pop("answer", "goes"), **kw)


def attempt(user_id=1, **kw):
    return EnglishQuizAttempt(user_id=user_id, quiz_type="mixed", level="beginner", question_ids=[], **kw)


def add(*objs):
    db.session.add_all(objs)
    db.session.commit()
    return objs if len(objs) > 1 else objs[0]


def fails(fn):
    with pytest.raises(IntegrityError):
        fn()
        db.session.commit()
    db.session.rollback()


# ---------------------------------------------------------------- schema shape

def test_new_tables_and_columns_exist_and_unused_columns_are_gone(ctx):
    insp = inspect(db.engine)
    tables = set(insp.get_table_names())
    assert {"english_grammar_categories", "english_question_attempts"} <= tables
    cols = lambda t: {c["name"] for c in insp.get_columns(t)}  # noqa: E731
    assert {"category_id", "rules", "forms", "is_reviewed"} <= cols("english_grammar_lessons")
    assert {"order_index", "is_reviewed"} <= cols("english_quiz_questions")
    assert {"mode", "lesson_id"} <= cols("english_quiz_attempts")
    assert not {"answers", "topics_missed"} & cols("english_quiz_attempts")
    checks = {c["name"] for c in insp.get_check_constraints("english_quiz_attempts")}
    assert "ck_english_quiz_attempts_mode" in checks
    with db.engine.connect() as c:
        assert c.execute(text("SELECT version_num FROM alembic_version")).scalar() == HEAD


def test_existing_stage1_and_stage2_indexes_are_untouched(ctx):
    insp = inspect(db.engine)
    names = lambda t: {i["name"] for i in insp.get_indexes(t)}  # noqa: E731
    assert {"uq_users_email_lower", "uq_users_username_lower"} <= names("users")
    assert "uq_personal_memories_user_key_active" in names("personal_memories")
    assert "ix_english_vocabulary_word_trgm" in names("english_vocabulary")


# ---------------------------------------------------------------- content tables

def test_category_slug_is_unique(ctx):
    add(category())
    fails(lambda: db.session.add(category(name="Tenses 2")))


def test_lesson_requires_a_category_and_category_cannot_be_deleted_while_used(ctx):
    cat = add(category())
    fails(lambda: db.session.add(EnglishGrammarLesson(slug="x", level="beginner", title="X", explanation_en="e",
                                                      explanation_ta="t")))
    les = add(lesson(cat))
    fails(lambda: db.session.execute(delete(EnglishGrammarCategory).where(EnglishGrammarCategory.id == cat.id)))
    assert db.session.get(EnglishGrammarLesson, les.id) is not None


def test_defaults_mark_new_content_unreviewed(ctx, user):
    cat = add(category())
    les = add(lesson(cat, rules=[{"rule_en": "Add -s for he/she/it", "rule_ta": "...", "structure": "S + V1(s)"}],
                     forms={"negative": [{"structure": "S + do/does not + V1", "en": "She does not go.", "ta": "..."}]}))
    q = add(question(les))
    a = add(attempt())
    assert les.is_reviewed is False and q.is_reviewed is False and q.order_index == 0
    assert a.mode == "quiz"
    assert les.forms["negative"][0]["en"] == "She does not go."
    # database-level defaults too (rows written without the ORM)
    db.session.execute(text("INSERT INTO english_quiz_questions (type, level, prompt, answer, source, is_active, "
                            "created_at, updated_at) VALUES ('grammar', 'beginner', 'p', '\"a\"', 'curated', true, "
                            "now(), now())"))
    row = db.session.execute(text("SELECT is_reviewed, order_index FROM english_quiz_questions WHERE prompt='p'")).one()
    assert tuple(row) == (False, 0)
    db.session.rollback()


@pytest.mark.parametrize("qtype", ["identify_error", "translate", "rearrange", "fill_blank"])
def test_new_and_existing_question_types_are_accepted(ctx, qtype):
    assert add(question(qtype=qtype)).id


def test_unknown_question_type_and_attempt_mode_are_rejected(ctx, user):
    fails(lambda: db.session.add(question(qtype="essay")))
    fails(lambda: db.session.add(attempt(mode="exam")))
    for mode in ("lesson_practice", "revision", "quiz"):
        assert add(attempt(mode=mode)).id


# ---------------------------------------------------------------- per-user records

def test_practice_history_survives_lesson_removal(ctx, user):
    cat = add(category())
    les = add(lesson(cat))
    q = add(question(les))
    a = add(attempt(mode="lesson_practice", lesson_id=les.id))
    add(EnglishQuestionAttempt(user_id=1, attempt_id=a.id, question_id=q.id, answer_given="goes", is_correct=True))
    db.session.execute(delete(EnglishGrammarLesson).where(EnglishGrammarLesson.id == les.id))
    db.session.commit()
    db.session.expire_all()
    assert db.session.get(EnglishQuizAttempt, a.id).lesson_id is None  # attempt kept
    assert db.session.get(EnglishQuizQuestion, q.id).lesson_id is None  # question kept (Stage 1 SET NULL)
    assert db.session.query(EnglishQuestionAttempt).count() == 1


def test_one_answer_per_question_per_attempt(ctx, user):
    q = add(question())
    a = add(attempt())
    add(EnglishQuestionAttempt(user_id=1, attempt_id=a.id, question_id=q.id, answer_given="go", is_correct=False))
    fails(lambda: db.session.add(EnglishQuestionAttempt(user_id=1, attempt_id=a.id, question_id=q.id,
                                                        answer_given="goes", is_correct=True)))
    a2 = add(attempt())  # the same question in a later session is a new answer
    add(EnglishQuestionAttempt(user_id=1, attempt_id=a2.id, question_id=q.id, answer_given=["goes"], is_correct=True))
    assert db.session.query(EnglishQuestionAttempt).count() == 2


@pytest.mark.parametrize("parent", ["attempt", "question", "user"])
def test_answers_are_deleted_with_their_attempt_question_or_user(ctx, user, parent):
    q = add(question())
    a = add(attempt())
    add(EnglishQuestionAttempt(user_id=1, attempt_id=a.id, question_id=q.id, answer_given="go", is_correct=False))
    table = {"attempt": (EnglishQuizAttempt, a.id), "question": (EnglishQuizQuestion, q.id), "user": (User, 1)}[parent]
    db.session.execute(delete(table[0]).where(table[0].id == table[1]))
    db.session.commit()
    assert db.session.query(EnglishQuestionAttempt).count() == 0


def test_lesson_progress_uses_the_existing_progress_table(ctx, user):
    les = add(lesson(add(category())))
    add(EnglishUserProgress(user_id=1, item_type="lesson", lesson_id=les.id, status="completed", score=0.8))
    fails(lambda: db.session.add(EnglishUserProgress(user_id=1, item_type="lesson", lesson_id=les.id)))


# ---------------------------------------------------------------- migration round trip and guards

def _columns(table):
    return {c["name"] for c in inspect(db.engine).get_columns(table)}


def _version():
    with db.engine.connect() as c:
        return c.execute(text("SELECT version_num FROM alembic_version")).scalar()


def test_migration_round_trip_and_data_guards(app, ctx, capfd):
    """Runs on the test database only (conftest refuses any other). Always leaves the schema at head."""
    from flask_migrate import downgrade, upgrade
    db.session.remove()
    try:
        # downgrade refuses while grammar content exists, and changes nothing
        with db.engine.begin() as c:
            c.execute(text("INSERT INTO english_grammar_categories (slug, name, name_ta, order_index, is_active, "
                           "created_at, updated_at) VALUES ('nouns', 'Nouns', 'பெயர்ச்சொற்கள்', 1, true, now(), now())"))
        with pytest.raises(SystemExit):  # flask_migrate logs the guard's RuntimeError and exits
            downgrade(revision=STAGE1)
        assert "english_grammar_categories: 1 row" in capfd.readouterr().err
        assert _version() == HEAD and "category_id" in _columns("english_grammar_lessons")  # rolled back whole
        with db.engine.begin() as c:
            c.execute(text("DELETE FROM english_grammar_categories"))

        # clean downgrade restores the Stage 1 shape
        downgrade(revision=STAGE1)
        assert _version() == STAGE1
        assert "english_grammar_categories" not in inspect(db.engine).get_table_names()
        assert {"answers", "topics_missed"} <= _columns("english_quiz_attempts")
        assert not {"mode", "lesson_id"} & _columns("english_quiz_attempts")
        assert not {"category_id", "is_reviewed"} & _columns("english_grammar_lessons")

        # upgrade refuses while a changed table holds rows, and changes nothing
        with db.engine.begin() as c:
            c.execute(text("INSERT INTO english_grammar_lessons (slug, level, order_index, title, explanation_en, "
                           "explanation_ta, is_active, created_at, updated_at) VALUES "
                           "('old', 'beginner', 1, 'Old', 'e', 't', true, now(), now())"))
        with pytest.raises(SystemExit):
            upgrade()
        assert "english_grammar_lessons has 1 row" in capfd.readouterr().err
        assert _version() == STAGE1 and "english_grammar_categories" not in inspect(db.engine).get_table_names()
        with db.engine.begin() as c:
            c.execute(text("DELETE FROM english_grammar_lessons"))
    finally:
        db.session.remove()
        upgrade()
    assert _version() == HEAD
    assert {"category_id", "rules", "forms", "is_reviewed"} <= _columns("english_grammar_lessons")

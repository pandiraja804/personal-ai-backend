"""English Learning Assistant, stage 1: schema, learner profile API, user isolation and streaks."""
from datetime import date

import pytest
from sqlalchemy import inspect
from sqlalchemy.exc import IntegrityError

from app.extensions import db
from app.models import (EnglishConversation, EnglishConversationMessage, EnglishGrammarCategory, EnglishGrammarLesson,
                        EnglishLearnerProfile, EnglishSavedWord, EnglishUserProgress, EnglishVocabulary, User)
from app.models.english import normalize_word
from app.services import english_progress_service as progress

TABLES = {"english_vocabulary", "english_grammar_lessons", "english_user_progress", "english_saved_words",
          "english_quiz_questions", "english_quiz_attempts", "english_conversations",
          "english_conversation_messages", "english_learner_profiles"}


def word(w="Abandon", pos="verb", **kw):
    return EnglishVocabulary(word=w, word_normalized=normalize_word(w), part_of_speech=pos,
                             tamil_meaning=kw.pop("tamil_meaning", "கைவிடு"), **kw)


def lesson(slug="present-tense"):
    cat = EnglishGrammarCategory(slug=f"cat-{slug}", name="Tenses", name_ta="...")  # lessons need a category (stage 3)
    db.session.add(cat)
    db.session.flush()
    return EnglishGrammarLesson(slug=slug, category_id=cat.id, level="beginner", order_index=1, title="Present Tense",
                                explanation_en="...", explanation_ta="...")


@pytest.fixture
def two_users(ctx):
    db.session.add_all([User(id=1, name="One"), User(id=2, name="Two")])
    db.session.commit()


# ---------------------------------------------------------------- schema

def test_tables_and_search_index_exist(ctx):
    insp = inspect(db.engine)
    assert TABLES <= set(insp.get_table_names())
    if db.engine.dialect.name == "postgresql":
        names = {ix["name"] for ix in insp.get_indexes("english_vocabulary")}
        assert "ix_english_vocabulary_word_trgm" in names


def test_vocabulary_has_one_entry_per_word_and_part_of_speech(ctx):
    db.session.add_all([word("Abandon"), word("abandon", pos="noun")])  # same word, other part of speech: allowed
    db.session.commit()
    db.session.add(word("  ABANDON ", pos="verb"))
    with pytest.raises(IntegrityError):
        db.session.commit()
    db.session.rollback()
    assert normalize_word("  Look   up ") == "look up"


@pytest.mark.parametrize("field,value", [("part_of_speech", "gerund"), ("difficulty", "expert"), ("source", "web")])
def test_vocabulary_rejects_unknown_values(ctx, field, value):
    w = word()
    setattr(w, field, value)
    db.session.add(w)
    with pytest.raises(IntegrityError):
        db.session.commit()
    db.session.rollback()


def test_progress_targets_exactly_one_item(ctx, two_users):
    w, l = word(), lesson()
    db.session.add_all([w, l])
    db.session.commit()
    db.session.add(EnglishUserProgress(user_id=1, item_type="word", word_id=w.id, lesson_id=l.id))
    with pytest.raises(IntegrityError):
        db.session.commit()
    db.session.rollback()
    db.session.add(EnglishUserProgress(user_id=1, item_type="lesson", word_id=w.id))
    with pytest.raises(IntegrityError):
        db.session.commit()
    db.session.rollback()
    db.session.add_all([EnglishUserProgress(user_id=1, item_type="word", word_id=w.id),
                        EnglishUserProgress(user_id=1, item_type="lesson", lesson_id=l.id),
                        EnglishUserProgress(user_id=2, item_type="word", word_id=w.id)])
    db.session.commit()
    db.session.add(EnglishUserProgress(user_id=1, item_type="word", word_id=w.id))  # duplicate for the same user
    with pytest.raises(IntegrityError):
        db.session.commit()
    db.session.rollback()


def test_saved_word_once_per_user(ctx, two_users):
    w = word()
    db.session.add(w)
    db.session.commit()
    db.session.add_all([EnglishSavedWord(user_id=1, word_id=w.id), EnglishSavedWord(user_id=2, word_id=w.id)])
    db.session.commit()
    db.session.add(EnglishSavedWord(user_id=1, word_id=w.id))
    with pytest.raises(IntegrityError):
        db.session.commit()
    db.session.rollback()


def test_conversation_retry_is_not_stored_twice(ctx, two_users):
    c = EnglishConversation(user_id=1, mode="practice", scenario="office", level="beginner")
    db.session.add(c)
    db.session.commit()
    db.session.add(EnglishConversationMessage(conversation_id=c.id, user_id=1, role="user", content="hi",
                                              client_message_id="m1"))
    db.session.commit()
    db.session.add(EnglishConversationMessage(conversation_id=c.id, user_id=1, role="user", content="hi",
                                              client_message_id="m1"))
    with pytest.raises(IntegrityError):
        db.session.commit()
    db.session.rollback()


def test_conversation_rejects_unknown_scenario(ctx, two_users):
    db.session.add(EnglishConversation(user_id=1, mode="practice", scenario="party", level="beginner"))
    with pytest.raises(IntegrityError):
        db.session.commit()
    db.session.rollback()


def test_user_records_are_deleted_with_the_user_but_shared_content_stays(ctx, two_users):
    w = word()
    db.session.add(w)
    db.session.commit()
    db.session.add_all([EnglishLearnerProfile(user_id=2), EnglishSavedWord(user_id=2, word_id=w.id),
                        EnglishUserProgress(user_id=2, item_type="word", word_id=w.id)])
    db.session.commit()
    db.session.delete(db.session.get(User, 2))
    db.session.commit()
    db.session.expire_all()
    assert db.session.query(EnglishLearnerProfile).count() == 0
    assert db.session.query(EnglishSavedWord).count() == 0
    assert db.session.query(EnglishUserProgress).count() == 0
    assert db.session.query(EnglishVocabulary).count() == 1


# ---------------------------------------------------------------- learner profile API

def api(client, method, body=None, user="1"):
    r = getattr(client, method)("/api/v1/english/progress/profile", json=body, headers={"X-User-Id": user})
    return r.status_code, r.get_json()


def test_profile_created_with_defaults(client):
    s, body = api(client, "get")
    assert s == 200
    d = body["data"]
    assert (d["level"], d["daily_word_goal"], d["explanation_language"], d["current_streak"]) == \
        ("beginner", 5, "tamil", 0)
    assert d["options"]["daily_word_goal"] == [5, 10, 20, 30, 50]


@pytest.mark.parametrize("goal", [5, 10, 20, 30, 50])
def test_every_daily_goal_option_is_saved(client, goal):
    s, body = api(client, "patch", {"daily_word_goal": goal})
    assert s == 200 and body["data"]["daily_word_goal"] == goal
    assert api(client, "get")[1]["data"]["daily_word_goal"] == goal  # stored, not just echoed


def test_profile_update(client):
    s, body = api(client, "put", {"level": "intermediate", "daily_word_goal": 10, "explanation_language": "tanglish"})
    assert s == 200 and body["data"]["level"] == "intermediate" and body["data"]["daily_word_goal"] == 10
    s, body = api(client, "patch", {"level": "advanced"})
    assert body["data"]["level"] == "advanced" and body["data"]["explanation_language"] == "tanglish"


@pytest.mark.parametrize("body", [{"level": "expert"}, {"daily_word_goal": 7}, {"daily_word_goal": True},
                                  {"daily_word_goal": 15}, {"daily_word_goal": 60}, {"daily_word_goal": 0},
                                  {"daily_word_goal": "5"}, {"explanation_language": "hindi"},
                                  {"current_streak": 99}, {}])
def test_profile_update_is_validated(client, body):
    s, resp = api(client, "put", body)
    assert s == 422 and resp["error"]["code"] == "VALIDATION_ERROR"
    assert api(client, "get")[1]["data"]["current_streak"] == 0


def test_profiles_are_isolated(client, app):
    with app.app_context():
        db.session.add_all([User(id=1, name="One"), User(id=2, name="Two")])
        db.session.commit()
    api(client, "put", {"level": "advanced"}, user="1")
    assert api(client, "get", user="2")[1]["data"]["level"] == "beginner"
    assert api(client, "get", user="1")[1]["data"]["level"] == "advanced"


# ---------------------------------------------------------------- streaks

def test_streak_counts_consecutive_days(ctx, two_users):
    d1, d2, d4 = date(2026, 12, 7), date(2026, 12, 8), date(2026, 12, 10)
    assert progress.record_activity(1, d1).current_streak == 1
    assert progress.record_activity(1, d1).current_streak == 1  # same day twice
    p = progress.record_activity(1, d2)
    assert (p.current_streak, p.longest_streak) == (2, 2)
    assert progress.effective_streak(p, date(2026, 12, 9)) == 2   # still alive the next day
    assert progress.effective_streak(p, d4) == 0                  # a missed day breaks it
    p = progress.record_activity(1, d4)
    assert (p.current_streak, p.longest_streak) == (1, 2)
    assert progress.record_activity(1, d2).current_streak == 1    # an earlier date never inflates it
    assert progress.get_profile(2).current_streak == 0            # other users unaffected


def test_streak_day_follows_the_users_timezone(client, app, freeze):
    # 20:00 UTC on Dec 7 is already Dec 8 in India but still Dec 7 in New York.
    freeze("2026-12-08 01:30")  # Asia/Kolkata local time
    with app.app_context():
        db.session.add_all([User(id=1, name="India", timezone="Asia/Kolkata"),
                            User(id=2, name="NY", timezone="America/New_York")])
        db.session.commit()
    from app.utils.datetime_utils import user_timezone
    with app.app_context():
        with user_timezone("Asia/Kolkata"):
            assert progress.record_activity(1).last_active_date == date(2026, 12, 8)
        with user_timezone("America/New_York"):
            assert progress.record_activity(2).last_active_date == date(2026, 12, 7)

"""English Learning Assistant.

Shared content (same for every user): vocabulary, grammar categories and lessons, quiz / practice questions.
Per-user records (always filtered by user_id, deleted with the user): learner profile, progress,
saved words, quiz / practice attempts, answers to individual questions, and English conversations. English conversations are kept apart from the
Personal Assistant chat (chat_sessions / chat_messages), so the two histories never mix.
"""
from datetime import date, datetime

from sqlalchemy import (JSON, Boolean, CheckConstraint, Date, DateTime, Float, ForeignKey, Index, Integer, String,
                        Text, UniqueConstraint)
from sqlalchemy.orm import Mapped, mapped_column

from ..utils.datetime_utils import utcnow_naive
from .base import TimestampMixin, db, in_check, ser

LEVELS = ("beginner", "intermediate", "advanced")
PARTS_OF_SPEECH = ("noun", "pronoun", "verb", "adjective", "adverb", "preposition", "conjunction", "interjection",
                   "determiner", "phrasal_verb", "idiom", "phrase")
CONTENT_SOURCES = ("curated", "import", "generated", "ai")
QUESTION_TYPES = ("multiple_choice", "fill_blank", "sentence_correction", "word_meaning", "grammar",
                  "rearrange", "identify_error", "translate")
EXPLANATION_LANGUAGES = ("english", "tamil", "tanglish")
DAILY_WORD_GOALS = (5, 10, 20, 30, 50)
PROGRESS_ITEM_TYPES = ("word", "lesson")
PROGRESS_STATUSES = ("learning", "learned", "completed")
ATTEMPT_STATUSES = ("started", "completed")
# What an attempt is: practice at the end of a grammar lesson, revision of earlier mistakes, or a quiz.
ATTEMPT_MODES = ("lesson_practice", "revision", "quiz")
CONVERSATION_MODES = ("teacher", "practice")
SCENARIOS = ("daily", "office", "interview", "professional", "everyday")


def normalize_word(word: str) -> str:
    """Key used to keep one entry per word and part of speech ("  Abandon " -> "abandon")."""
    return " ".join((word or "").split()).lower()


# ---------------------------------------------------------------- shared content

class EnglishVocabulary(TimestampMixin, db.Model):
    __tablename__ = "english_vocabulary"
    __table_args__ = (
        UniqueConstraint("word_normalized", "part_of_speech", name="uq_english_vocabulary_word_pos"),
        CheckConstraint(in_check("part_of_speech", PARTS_OF_SPEECH), name="ck_english_vocabulary_pos"),
        CheckConstraint(in_check("difficulty", LEVELS), name="ck_english_vocabulary_difficulty"),
        CheckConstraint(in_check("source", CONTENT_SOURCES), name="ck_english_vocabulary_source"),
        Index("ix_english_vocabulary_difficulty_rank", "difficulty", "frequency_rank"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    word: Mapped[str] = mapped_column(String(100), nullable=False)
    word_normalized: Mapped[str] = mapped_column(String(100), nullable=False)
    part_of_speech: Mapped[str] = mapped_column(String(20), nullable=False)
    tamil_meaning: Mapped[str] = mapped_column(Text, nullable=False)
    simple_definition: Mapped[str | None] = mapped_column(Text)
    pronunciation_ipa: Mapped[str | None] = mapped_column(String(100))
    pronunciation_hint: Mapped[str | None] = mapped_column(String(100))
    examples: Mapped[list | None] = mapped_column(JSON)  # [{"en": "...", "ta": "..."}]
    synonyms: Mapped[list | None] = mapped_column(JSON)
    antonyms: Mapped[list | None] = mapped_column(JSON)
    difficulty: Mapped[str] = mapped_column(String(20), default="beginner", nullable=False)
    cefr_level: Mapped[str | None] = mapped_column(String(2))  # A1..C2
    frequency_rank: Mapped[int | None] = mapped_column(Integer)
    source: Mapped[str] = mapped_column(String(20), default="curated", nullable=False)
    # False for AI-filled entries nobody has checked yet (shown with a note in the UI).
    is_reviewed: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    def to_dict(self) -> dict:
        return {
            "id": self.id, "word": self.word, "part_of_speech": self.part_of_speech,
            "tamil_meaning": self.tamil_meaning, "simple_definition": self.simple_definition,
            "pronunciation_ipa": self.pronunciation_ipa, "pronunciation_hint": self.pronunciation_hint,
            "examples": self.examples or [], "synonyms": self.synonyms or [], "antonyms": self.antonyms or [],
            "difficulty": self.difficulty, "cefr_level": self.cefr_level, "frequency_rank": self.frequency_rank,
            "source": self.source, "is_reviewed": self.is_reviewed,
        }


class EnglishGrammarCategory(TimestampMixin, db.Model):
    """A grammar topic (Nouns, Tenses, Punctuation, ...). Lessons are its subtopics, at any level."""
    __tablename__ = "english_grammar_categories"
    __table_args__ = (Index("ix_english_grammar_categories_order", "order_index"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    slug: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    name_ta: Mapped[str] = mapped_column(String(200), nullable=False)
    description_en: Mapped[str | None] = mapped_column(Text)
    description_ta: Mapped[str | None] = mapped_column(Text)
    icon: Mapped[str | None] = mapped_column(String(40))  # an app icon name
    order_index: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class EnglishGrammarLesson(TimestampMixin, db.Model):
    __tablename__ = "english_grammar_lessons"
    __table_args__ = (
        CheckConstraint(in_check("level", LEVELS), name="ck_english_grammar_lessons_level"),
        Index("ix_english_grammar_lessons_level_order", "level", "order_index"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    slug: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    # A category can't be deleted while it still has lessons.
    category_id: Mapped[int] = mapped_column(ForeignKey("english_grammar_categories.id", ondelete="RESTRICT"),
                                             nullable=False, index=True)
    level: Mapped[str] = mapped_column(String(20), nullable=False)
    order_index: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    summary: Mapped[str | None] = mapped_column(Text)
    explanation_en: Mapped[str] = mapped_column(Text, nullable=False)
    explanation_ta: Mapped[str] = mapped_column(Text, nullable=False)
    examples: Mapped[list | None] = mapped_column(JSON)          # [{"en", "ta", "note"}]
    real_life_usage: Mapped[list | None] = mapped_column(JSON)   # ["..."]
    common_mistakes: Mapped[list | None] = mapped_column(JSON)   # [{"wrong", "right", "why"}]
    # Rules and structures: [{"rule_en", "rule_ta", "structure"}], e.g. structure "Subject + V1(s/es) + Object".
    rules: Mapped[list | None] = mapped_column(JSON)
    # Sentence forms, where the topic has them:
    # {"positive" | "negative" | "question": [{"structure", "en", "ta"}]}
    forms: Mapped[dict | None] = mapped_column(JSON)
    # Unused since practice questions moved to english_quiz_questions (lesson_id); kept to avoid an unrequested drop.
    practice: Mapped[list | None] = mapped_column(JSON)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    # False until a person has checked the (Claude-written) content; shown as "Not yet reviewed".
    is_reviewed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class EnglishQuizQuestion(TimestampMixin, db.Model):
    __tablename__ = "english_quiz_questions"
    __table_args__ = (
        CheckConstraint(in_check("type", QUESTION_TYPES), name="ck_english_quiz_questions_type"),
        CheckConstraint(in_check("level", LEVELS), name="ck_english_quiz_questions_level"),
        CheckConstraint(in_check("source", CONTENT_SOURCES), name="ck_english_quiz_questions_source"),
        Index("ix_english_quiz_questions_type_level_topic", "type", "level", "topic"),
        Index("ix_english_quiz_questions_lesson_order", "lesson_id", "order_index"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    type: Mapped[str] = mapped_column(String(30), nullable=False)
    level: Mapped[str] = mapped_column(String(20), nullable=False)
    topic: Mapped[str | None] = mapped_column(String(100))
    lesson_id: Mapped[int | None] = mapped_column(ForeignKey("english_grammar_lessons.id", ondelete="SET NULL"),
                                                  index=True)
    word_id: Mapped[int | None] = mapped_column(ForeignKey("english_vocabulary.id", ondelete="SET NULL"), index=True)
    order_index: Mapped[int] = mapped_column(Integer, default=0, nullable=False)  # position within its lesson
    prompt: Mapped[str] = mapped_column(Text, nullable=False)
    options: Mapped[list | None] = mapped_column(JSON)
    answer: Mapped[dict | list | str] = mapped_column(JSON, nullable=False)  # never sent before submission
    explanation_en: Mapped[str | None] = mapped_column(Text)
    explanation_ta: Mapped[str | None] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(20), default="curated", nullable=False)
    # Hash of type + normalised prompt: keeps generated questions from being stored twice.
    fingerprint: Mapped[str | None] = mapped_column(String(64), unique=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_reviewed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


# ---------------------------------------------------------------- per-user records

class EnglishLearnerProfile(TimestampMixin, db.Model):
    """One per user: learning level, daily goal, preferred explanation language and streak."""
    __tablename__ = "english_learner_profiles"
    __table_args__ = (
        CheckConstraint(in_check("level", LEVELS), name="ck_english_learner_profiles_level"),
        CheckConstraint(in_check("explanation_language", EXPLANATION_LANGUAGES),
                        name="ck_english_learner_profiles_language"),
        CheckConstraint(f"daily_word_goal IN ({', '.join(map(str, DAILY_WORD_GOALS))})",
                        name="ck_english_learner_profiles_goal"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True, nullable=False)
    level: Mapped[str] = mapped_column(String(20), default="beginner", nullable=False)
    daily_word_goal: Mapped[int] = mapped_column(Integer, default=5, nullable=False)
    explanation_language: Mapped[str] = mapped_column(String(20), default="tamil", nullable=False)
    current_streak: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    longest_streak: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_active_date: Mapped[date | None] = mapped_column(Date)  # in the user's own timezone

    def to_dict(self) -> dict:
        return {"level": self.level, "daily_word_goal": self.daily_word_goal,
                "explanation_language": self.explanation_language, "current_streak": self.current_streak,
                "longest_streak": self.longest_streak, "last_active_date": ser(self.last_active_date),
                "updated_at": ser(self.updated_at)}


class EnglishUserProgress(TimestampMixin, db.Model):
    """A user's progress on one word or one lesson (exactly one of word_id / lesson_id is set)."""
    __tablename__ = "english_user_progress"
    __table_args__ = (
        UniqueConstraint("user_id", "word_id", name="uq_english_user_progress_word"),
        UniqueConstraint("user_id", "lesson_id", name="uq_english_user_progress_lesson"),
        CheckConstraint(in_check("item_type", PROGRESS_ITEM_TYPES), name="ck_english_user_progress_type"),
        CheckConstraint(in_check("status", PROGRESS_STATUSES), name="ck_english_user_progress_status"),
        CheckConstraint("(item_type = 'word' AND word_id IS NOT NULL AND lesson_id IS NULL) OR "
                        "(item_type = 'lesson' AND lesson_id IS NOT NULL AND word_id IS NULL)",
                        name="ck_english_user_progress_target"),
        Index("ix_english_user_progress_user_review", "user_id", "next_review_at"),
        Index("ix_english_user_progress_user_type_status", "user_id", "item_type", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    item_type: Mapped[str] = mapped_column(String(10), nullable=False)
    word_id: Mapped[int | None] = mapped_column(ForeignKey("english_vocabulary.id", ondelete="CASCADE"), index=True)
    lesson_id: Mapped[int | None] = mapped_column(ForeignKey("english_grammar_lessons.id", ondelete="CASCADE"),
                                                  index=True)
    status: Mapped[str] = mapped_column(String(20), default="learning", nullable=False)
    score: Mapped[float | None] = mapped_column(Float)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    review_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_reviewed_at: Mapped[datetime | None] = mapped_column(DateTime)
    next_review_at: Mapped[datetime | None] = mapped_column(DateTime)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime)


class EnglishSavedWord(db.Model):
    __tablename__ = "english_saved_words"
    __table_args__ = (UniqueConstraint("user_id", "word_id", name="uq_english_saved_words_user_word"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    word_id: Mapped[int] = mapped_column(ForeignKey("english_vocabulary.id", ondelete="CASCADE"), nullable=False,
                                         index=True)
    note: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow_naive, nullable=False)


class EnglishQuizAttempt(db.Model):
    """One practice / revision / quiz session: the questions served (so only those can be answered) and,
    once submitted, the totals. Each answer is a row in english_question_attempts."""
    __tablename__ = "english_quiz_attempts"
    __table_args__ = (
        CheckConstraint(in_check("status", ATTEMPT_STATUSES), name="ck_english_quiz_attempts_status"),
        CheckConstraint(in_check("level", LEVELS), name="ck_english_quiz_attempts_level"),
        CheckConstraint(in_check("mode", ATTEMPT_MODES), name="ck_english_quiz_attempts_mode"),
        Index("ix_english_quiz_attempts_user_completed", "user_id", "completed_at"),
        Index("ix_english_quiz_attempts_user_lesson", "user_id", "lesson_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    mode: Mapped[str] = mapped_column(String(20), default="quiz", nullable=False)
    # The lesson practised (lesson_practice); the history is kept if the lesson is later removed.
    lesson_id: Mapped[int | None] = mapped_column(ForeignKey("english_grammar_lessons.id", ondelete="SET NULL"),
                                                  index=True)
    quiz_type: Mapped[str] = mapped_column(String(30), nullable=False)  # a question type, or "mixed"
    level: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="started", nullable=False)
    question_ids: Mapped[list] = mapped_column(JSON, nullable=False)
    total: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    correct: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    score_pct: Mapped[float | None] = mapped_column(Float)
    started_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow_naive, nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime)


class EnglishQuestionAttempt(db.Model):
    """One answer to one question within an attempt. The source for questions attempted, correct / incorrect
    counts, weak topics, practice history and revision of wrong answers (latest answer per question).
    user_id repeats the attempt's owner so per-user queries need no join; the service always sets both."""
    __tablename__ = "english_question_attempts"
    __table_args__ = (
        UniqueConstraint("attempt_id", "question_id", name="uq_english_question_attempts_attempt_question"),
        Index("ix_english_question_attempts_user_question", "user_id", "question_id", "answered_at"),
        Index("ix_english_question_attempts_user_answered", "user_id", "answered_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    attempt_id: Mapped[int] = mapped_column(ForeignKey("english_quiz_attempts.id", ondelete="CASCADE"),
                                            nullable=False)
    question_id: Mapped[int] = mapped_column(ForeignKey("english_quiz_questions.id", ondelete="CASCADE"),
                                             nullable=False, index=True)
    answer_given: Mapped[dict | list | str] = mapped_column(JSON, nullable=False)  # as submitted
    is_correct: Mapped[bool] = mapped_column(Boolean, nullable=False)
    answered_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow_naive, nullable=False)


class EnglishConversation(TimestampMixin, db.Model):
    __tablename__ = "english_conversations"
    __table_args__ = (
        CheckConstraint(in_check("mode", CONVERSATION_MODES), name="ck_english_conversations_mode"),
        CheckConstraint(f"scenario IS NULL OR {in_check('scenario', SCENARIOS)}",
                        name="ck_english_conversations_scenario"),
        CheckConstraint(in_check("level", LEVELS), name="ck_english_conversations_level"),
        Index("ix_english_conversations_user_last", "user_id", "last_message_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    mode: Mapped[str] = mapped_column(String(20), nullable=False)
    scenario: Mapped[str | None] = mapped_column(String(20))
    level: Mapped[str] = mapped_column(String(20), nullable=False)
    title: Mapped[str] = mapped_column(String(200), default="New conversation", nullable=False)
    last_message_at: Mapped[datetime | None] = mapped_column(DateTime)


class EnglishConversationMessage(db.Model):
    __tablename__ = "english_conversation_messages"
    __table_args__ = (
        CheckConstraint("role IN ('user', 'assistant')", name="ck_english_conversation_messages_role"),
        UniqueConstraint("conversation_id", "client_message_id", name="uq_english_conversation_messages_client"),
        Index("ix_english_conversation_messages_conv_id", "conversation_id", "id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    conversation_id: Mapped[int] = mapped_column(ForeignKey("english_conversations.id", ondelete="CASCADE"),
                                                 nullable=False)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    role: Mapped[str] = mapped_column(String(20), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    # Mistakes found in the user's message: [{"original", "corrected", "explanation_en", "explanation_ta", "category"}]
    corrections: Mapped[list | None] = mapped_column(JSON)
    client_message_id: Mapped[str | None] = mapped_column(String(64))  # retry of the same message is not stored twice
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow_naive, nullable=False)

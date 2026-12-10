"""english learning tables (English Learning Assistant, stage 1)

Additive only: creates nine new english_* tables. No existing table, column, index or row is changed.
On PostgreSQL it also adds a trigram index for fast word search (pg_trgm), when that extension is
available; without it search still works, only slower on very large word lists.

Revision ID: a1e5c7b9d2f4
Revises: f7a3c9d2e8b4
Create Date: 2026-12-10
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'a1e5c7b9d2f4'
down_revision = 'f7a3c9d2e8b4'
branch_labels = None
depends_on = None


TRGM_INDEX = "ix_english_vocabulary_word_trgm"


def _create_trigram_index():
    """GIN trigram index on english_vocabulary.word_normalized (PostgreSQL with pg_trgm only)."""
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    if not bind.execute(sa.text("SELECT 1 FROM pg_available_extensions WHERE name = 'pg_trgm'")).scalar():
        return
    try:
        with bind.begin_nested():  # a missing privilege must not abort the whole migration
            bind.execute(sa.text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
    except Exception:  # noqa: BLE001 - optional optimisation only
        return
    op.create_index(TRGM_INDEX, "english_vocabulary", ["word_normalized"], postgresql_using="gin",
                    postgresql_ops={"word_normalized": "gin_trgm_ops"})


def upgrade():
    if "english_vocabulary" in sa.inspect(op.get_bind()).get_table_names():
        return  # already created (e.g. by hand); nothing to do
    op.create_table('english_grammar_lessons',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('slug', sa.String(length=100), nullable=False),
    sa.Column('level', sa.String(length=20), nullable=False),
    sa.Column('order_index', sa.Integer(), nullable=False),
    sa.Column('title', sa.String(length=200), nullable=False),
    sa.Column('summary', sa.Text(), nullable=True),
    sa.Column('explanation_en', sa.Text(), nullable=False),
    sa.Column('explanation_ta', sa.Text(), nullable=False),
    sa.Column('examples', sa.JSON(), nullable=True),
    sa.Column('real_life_usage', sa.JSON(), nullable=True),
    sa.Column('common_mistakes', sa.JSON(), nullable=True),
    sa.Column('practice', sa.JSON(), nullable=True),
    sa.Column('is_active', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), nullable=False),
    sa.CheckConstraint("level IN ('beginner', 'intermediate', 'advanced')", name='ck_english_grammar_lessons_level'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('slug')
    )
    with op.batch_alter_table('english_grammar_lessons', schema=None) as batch_op:
        batch_op.create_index('ix_english_grammar_lessons_level_order', ['level', 'order_index'], unique=False)

    op.create_table('english_vocabulary',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('word', sa.String(length=100), nullable=False),
    sa.Column('word_normalized', sa.String(length=100), nullable=False),
    sa.Column('part_of_speech', sa.String(length=20), nullable=False),
    sa.Column('tamil_meaning', sa.Text(), nullable=False),
    sa.Column('simple_definition', sa.Text(), nullable=True),
    sa.Column('pronunciation_ipa', sa.String(length=100), nullable=True),
    sa.Column('pronunciation_hint', sa.String(length=100), nullable=True),
    sa.Column('examples', sa.JSON(), nullable=True),
    sa.Column('synonyms', sa.JSON(), nullable=True),
    sa.Column('antonyms', sa.JSON(), nullable=True),
    sa.Column('difficulty', sa.String(length=20), nullable=False),
    sa.Column('cefr_level', sa.String(length=2), nullable=True),
    sa.Column('frequency_rank', sa.Integer(), nullable=True),
    sa.Column('source', sa.String(length=20), nullable=False),
    sa.Column('is_reviewed', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), nullable=False),
    sa.CheckConstraint("difficulty IN ('beginner', 'intermediate', 'advanced')", name='ck_english_vocabulary_difficulty'),
    sa.CheckConstraint("part_of_speech IN ('noun', 'pronoun', 'verb', 'adjective', 'adverb', 'preposition', 'conjunction', 'interjection', 'determiner', 'phrasal_verb', 'idiom', 'phrase')", name='ck_english_vocabulary_pos'),
    sa.CheckConstraint("source IN ('curated', 'import', 'generated', 'ai')", name='ck_english_vocabulary_source'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('word_normalized', 'part_of_speech', name='uq_english_vocabulary_word_pos')
    )
    with op.batch_alter_table('english_vocabulary', schema=None) as batch_op:
        batch_op.create_index('ix_english_vocabulary_difficulty_rank', ['difficulty', 'frequency_rank'], unique=False)

    op.create_table('english_conversations',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('mode', sa.String(length=20), nullable=False),
    sa.Column('scenario', sa.String(length=20), nullable=True),
    sa.Column('level', sa.String(length=20), nullable=False),
    sa.Column('title', sa.String(length=200), nullable=False),
    sa.Column('last_message_at', sa.DateTime(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), nullable=False),
    sa.CheckConstraint("level IN ('beginner', 'intermediate', 'advanced')", name='ck_english_conversations_level'),
    sa.CheckConstraint("mode IN ('teacher', 'practice')", name='ck_english_conversations_mode'),
    sa.CheckConstraint("scenario IS NULL OR scenario IN ('daily', 'office', 'interview', 'professional', 'everyday')", name='ck_english_conversations_scenario'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('english_conversations', schema=None) as batch_op:
        batch_op.create_index('ix_english_conversations_user_last', ['user_id', 'last_message_at'], unique=False)

    op.create_table('english_learner_profiles',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('level', sa.String(length=20), nullable=False),
    sa.Column('daily_word_goal', sa.Integer(), nullable=False),
    sa.Column('explanation_language', sa.String(length=20), nullable=False),
    sa.Column('current_streak', sa.Integer(), nullable=False),
    sa.Column('longest_streak', sa.Integer(), nullable=False),
    sa.Column('last_active_date', sa.Date(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), nullable=False),
    sa.CheckConstraint("explanation_language IN ('english', 'tamil', 'tanglish')", name='ck_english_learner_profiles_language'),
    sa.CheckConstraint("level IN ('beginner', 'intermediate', 'advanced')", name='ck_english_learner_profiles_level'),
    sa.CheckConstraint('daily_word_goal IN (5, 10)', name='ck_english_learner_profiles_goal'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('user_id')
    )
    op.create_table('english_quiz_attempts',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('quiz_type', sa.String(length=30), nullable=False),
    sa.Column('level', sa.String(length=20), nullable=False),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('question_ids', sa.JSON(), nullable=False),
    sa.Column('total', sa.Integer(), nullable=False),
    sa.Column('correct', sa.Integer(), nullable=False),
    sa.Column('score_pct', sa.Float(), nullable=True),
    sa.Column('answers', sa.JSON(), nullable=True),
    sa.Column('topics_missed', sa.JSON(), nullable=True),
    sa.Column('started_at', sa.DateTime(), nullable=False),
    sa.Column('completed_at', sa.DateTime(), nullable=True),
    sa.CheckConstraint("level IN ('beginner', 'intermediate', 'advanced')", name='ck_english_quiz_attempts_level'),
    sa.CheckConstraint("status IN ('started', 'completed')", name='ck_english_quiz_attempts_status'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('english_quiz_attempts', schema=None) as batch_op:
        batch_op.create_index('ix_english_quiz_attempts_user_completed', ['user_id', 'completed_at'], unique=False)

    op.create_table('english_quiz_questions',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('type', sa.String(length=30), nullable=False),
    sa.Column('level', sa.String(length=20), nullable=False),
    sa.Column('topic', sa.String(length=100), nullable=True),
    sa.Column('lesson_id', sa.Integer(), nullable=True),
    sa.Column('word_id', sa.Integer(), nullable=True),
    sa.Column('prompt', sa.Text(), nullable=False),
    sa.Column('options', sa.JSON(), nullable=True),
    sa.Column('answer', sa.JSON(), nullable=False),
    sa.Column('explanation_en', sa.Text(), nullable=True),
    sa.Column('explanation_ta', sa.Text(), nullable=True),
    sa.Column('source', sa.String(length=20), nullable=False),
    sa.Column('fingerprint', sa.String(length=64), nullable=True),
    sa.Column('is_active', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), nullable=False),
    sa.CheckConstraint("level IN ('beginner', 'intermediate', 'advanced')", name='ck_english_quiz_questions_level'),
    sa.CheckConstraint("source IN ('curated', 'import', 'generated', 'ai')", name='ck_english_quiz_questions_source'),
    sa.CheckConstraint("type IN ('multiple_choice', 'fill_blank', 'sentence_correction', 'word_meaning', 'grammar', 'rearrange')", name='ck_english_quiz_questions_type'),
    sa.ForeignKeyConstraint(['lesson_id'], ['english_grammar_lessons.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['word_id'], ['english_vocabulary.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('fingerprint')
    )
    with op.batch_alter_table('english_quiz_questions', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_english_quiz_questions_lesson_id'), ['lesson_id'], unique=False)
        batch_op.create_index('ix_english_quiz_questions_type_level_topic', ['type', 'level', 'topic'], unique=False)
        batch_op.create_index(batch_op.f('ix_english_quiz_questions_word_id'), ['word_id'], unique=False)

    op.create_table('english_saved_words',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('word_id', sa.Integer(), nullable=False),
    sa.Column('note', sa.String(length=500), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['word_id'], ['english_vocabulary.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('user_id', 'word_id', name='uq_english_saved_words_user_word')
    )
    with op.batch_alter_table('english_saved_words', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_english_saved_words_word_id'), ['word_id'], unique=False)

    op.create_table('english_user_progress',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('item_type', sa.String(length=10), nullable=False),
    sa.Column('word_id', sa.Integer(), nullable=True),
    sa.Column('lesson_id', sa.Integer(), nullable=True),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('score', sa.Float(), nullable=True),
    sa.Column('attempts', sa.Integer(), nullable=False),
    sa.Column('review_count', sa.Integer(), nullable=False),
    sa.Column('last_reviewed_at', sa.DateTime(), nullable=True),
    sa.Column('next_review_at', sa.DateTime(), nullable=True),
    sa.Column('completed_at', sa.DateTime(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), nullable=False),
    sa.CheckConstraint("(item_type = 'word' AND word_id IS NOT NULL AND lesson_id IS NULL) OR (item_type = 'lesson' AND lesson_id IS NOT NULL AND word_id IS NULL)", name='ck_english_user_progress_target'),
    sa.CheckConstraint("item_type IN ('word', 'lesson')", name='ck_english_user_progress_type'),
    sa.CheckConstraint("status IN ('learning', 'learned', 'completed')", name='ck_english_user_progress_status'),
    sa.ForeignKeyConstraint(['lesson_id'], ['english_grammar_lessons.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['word_id'], ['english_vocabulary.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('user_id', 'lesson_id', name='uq_english_user_progress_lesson'),
    sa.UniqueConstraint('user_id', 'word_id', name='uq_english_user_progress_word')
    )
    with op.batch_alter_table('english_user_progress', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_english_user_progress_lesson_id'), ['lesson_id'], unique=False)
        batch_op.create_index('ix_english_user_progress_user_review', ['user_id', 'next_review_at'], unique=False)
        batch_op.create_index('ix_english_user_progress_user_type_status', ['user_id', 'item_type', 'status'], unique=False)
        batch_op.create_index(batch_op.f('ix_english_user_progress_word_id'), ['word_id'], unique=False)

    op.create_table('english_conversation_messages',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('conversation_id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('role', sa.String(length=20), nullable=False),
    sa.Column('content', sa.Text(), nullable=False),
    sa.Column('corrections', sa.JSON(), nullable=True),
    sa.Column('client_message_id', sa.String(length=64), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.CheckConstraint("role IN ('user', 'assistant')", name='ck_english_conversation_messages_role'),
    sa.ForeignKeyConstraint(['conversation_id'], ['english_conversations.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('conversation_id', 'client_message_id', name='uq_english_conversation_messages_client')
    )
    with op.batch_alter_table('english_conversation_messages', schema=None) as batch_op:
        batch_op.create_index('ix_english_conversation_messages_conv_id', ['conversation_id', 'id'], unique=False)
        batch_op.create_index(batch_op.f('ix_english_conversation_messages_user_id'), ['user_id'], unique=False)

    _create_trigram_index()


def downgrade():
    insp = sa.inspect(op.get_bind())
    if "english_vocabulary" not in insp.get_table_names():
        return
    if TRGM_INDEX in {ix["name"] for ix in insp.get_indexes("english_vocabulary")}:
        op.drop_index(TRGM_INDEX, table_name="english_vocabulary")  # the pg_trgm extension itself is left in place

    with op.batch_alter_table('english_conversation_messages', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_english_conversation_messages_user_id'))
        batch_op.drop_index('ix_english_conversation_messages_conv_id')

    op.drop_table('english_conversation_messages')
    with op.batch_alter_table('english_user_progress', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_english_user_progress_word_id'))
        batch_op.drop_index('ix_english_user_progress_user_type_status')
        batch_op.drop_index('ix_english_user_progress_user_review')
        batch_op.drop_index(batch_op.f('ix_english_user_progress_lesson_id'))

    op.drop_table('english_user_progress')
    with op.batch_alter_table('english_saved_words', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_english_saved_words_word_id'))

    op.drop_table('english_saved_words')
    with op.batch_alter_table('english_quiz_questions', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_english_quiz_questions_word_id'))
        batch_op.drop_index('ix_english_quiz_questions_type_level_topic')
        batch_op.drop_index(batch_op.f('ix_english_quiz_questions_lesson_id'))

    op.drop_table('english_quiz_questions')
    with op.batch_alter_table('english_quiz_attempts', schema=None) as batch_op:
        batch_op.drop_index('ix_english_quiz_attempts_user_completed')

    op.drop_table('english_quiz_attempts')
    op.drop_table('english_learner_profiles')
    with op.batch_alter_table('english_conversations', schema=None) as batch_op:
        batch_op.drop_index('ix_english_conversations_user_last')

    op.drop_table('english_conversations')
    with op.batch_alter_table('english_vocabulary', schema=None) as batch_op:
        batch_op.drop_index('ix_english_vocabulary_difficulty_rank')

    op.drop_table('english_vocabulary')
    with op.batch_alter_table('english_grammar_lessons', schema=None) as batch_op:
        batch_op.drop_index('ix_english_grammar_lessons_level_order')

    op.drop_table('english_grammar_lessons')

"""english grammar schema (English Learning Assistant, stage 3 phase 1)

Changes only english_* tables, all of which are empty at this point (checked before anything is changed):

- new english_grammar_categories (grammar topics) and english_question_attempts (one row per answered question)
- english_grammar_lessons: + category_id (required, RESTRICT), rules, forms, is_reviewed
- english_quiz_questions:  + order_index, is_reviewed; question types + identify_error, translate
- english_quiz_attempts:   + mode (lesson_practice / revision / quiz), lesson_id (SET NULL);
                           - answers, topics_missed (never used; per-question results now live in
                             english_question_attempts)

No other table, column, index or row is touched. The upgrade refuses to run if a table it changes already
holds rows, and the downgrade refuses while any table it changes holds rows, so neither can half-apply or
silently drop content.

Revision ID: d9e3b7a1c5f2
Revises: a1e5c7b9d2f4
Create Date: 2026-12-10
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'd9e3b7a1c5f2'
down_revision = 'a1e5c7b9d2f4'
branch_labels = None
depends_on = None


OLD_TYPES = ('multiple_choice', 'fill_blank', 'sentence_correction', 'word_meaning', 'grammar', 'rearrange')
NEW_TYPES = OLD_TYPES + ('identify_error', 'translate')
MODES = ('lesson_practice', 'revision', 'quiz')
CHANGED_TABLES = ('english_grammar_categories', 'english_question_attempts', 'english_grammar_lessons',
                  'english_quiz_questions', 'english_quiz_attempts')


def _in(column, values):
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def _count(table, where=""):
    return op.get_bind().execute(sa.text(f"SELECT count(*) FROM {table} {where}")).scalar()


def upgrade():
    insp = sa.inspect(op.get_bind())
    if "english_grammar_categories" in insp.get_table_names():
        return  # already applied (e.g. by hand); nothing to do
    # A required category_id cannot be added to existing lessons, and answers / topics_missed must not be dropped
    # with data in them. Stop before changing anything.
    for table in ("english_grammar_lessons", "english_quiz_questions", "english_quiz_attempts"):
        rows = _count(table)
        if rows:
            raise RuntimeError(f"{table} has {rows} row(s); this migration expects it empty. Nothing was changed.")

    op.create_table('english_grammar_categories',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('slug', sa.String(length=100), nullable=False),
    sa.Column('name', sa.String(length=100), nullable=False),
    sa.Column('name_ta', sa.String(length=200), nullable=False),
    sa.Column('description_en', sa.Text(), nullable=True),
    sa.Column('description_ta', sa.Text(), nullable=True),
    sa.Column('icon', sa.String(length=40), nullable=True),
    sa.Column('order_index', sa.Integer(), nullable=False),
    sa.Column('is_active', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('slug')
    )
    with op.batch_alter_table('english_grammar_categories', schema=None) as batch_op:
        batch_op.create_index('ix_english_grammar_categories_order', ['order_index'], unique=False)

    with op.batch_alter_table('english_grammar_lessons', schema=None) as batch_op:
        batch_op.add_column(sa.Column('category_id', sa.Integer(), nullable=False))
        batch_op.add_column(sa.Column('rules', sa.JSON(), nullable=True))
        batch_op.add_column(sa.Column('forms', sa.JSON(), nullable=True))
        batch_op.add_column(sa.Column('is_reviewed', sa.Boolean(), server_default=sa.false(), nullable=False))
        batch_op.create_index(batch_op.f('ix_english_grammar_lessons_category_id'), ['category_id'], unique=False)
        batch_op.create_foreign_key('fk_english_grammar_lessons_category_id', 'english_grammar_categories',
                                    ['category_id'], ['id'], ondelete='RESTRICT')

    with op.batch_alter_table('english_quiz_questions', schema=None) as batch_op:
        batch_op.add_column(sa.Column('order_index', sa.Integer(), server_default='0', nullable=False))
        batch_op.add_column(sa.Column('is_reviewed', sa.Boolean(), server_default=sa.false(), nullable=False))
        batch_op.drop_constraint('ck_english_quiz_questions_type', type_='check')
        batch_op.create_check_constraint('ck_english_quiz_questions_type', _in('type', NEW_TYPES))
        batch_op.create_index('ix_english_quiz_questions_lesson_order', ['lesson_id', 'order_index'], unique=False)

    with op.batch_alter_table('english_quiz_attempts', schema=None) as batch_op:
        batch_op.add_column(sa.Column('mode', sa.String(length=20), server_default='quiz', nullable=False))
        batch_op.add_column(sa.Column('lesson_id', sa.Integer(), nullable=True))
        batch_op.create_check_constraint('ck_english_quiz_attempts_mode', _in('mode', MODES))
        batch_op.create_index(batch_op.f('ix_english_quiz_attempts_lesson_id'), ['lesson_id'], unique=False)
        batch_op.create_index('ix_english_quiz_attempts_user_lesson', ['user_id', 'lesson_id'], unique=False)
        batch_op.create_foreign_key('fk_english_quiz_attempts_lesson_id', 'english_grammar_lessons',
                                    ['lesson_id'], ['id'], ondelete='SET NULL')
        batch_op.drop_column('answers')
        batch_op.drop_column('topics_missed')

    op.create_table('english_question_attempts',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('attempt_id', sa.Integer(), nullable=False),
    sa.Column('question_id', sa.Integer(), nullable=False),
    sa.Column('answer_given', sa.JSON(), nullable=False),
    sa.Column('is_correct', sa.Boolean(), nullable=False),
    sa.Column('answered_at', sa.DateTime(), nullable=False),
    sa.ForeignKeyConstraint(['attempt_id'], ['english_quiz_attempts.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['question_id'], ['english_quiz_questions.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('attempt_id', 'question_id', name='uq_english_question_attempts_attempt_question')
    )
    with op.batch_alter_table('english_question_attempts', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_english_question_attempts_question_id'), ['question_id'], unique=False)
        batch_op.create_index('ix_english_question_attempts_user_answered', ['user_id', 'answered_at'], unique=False)
        batch_op.create_index('ix_english_question_attempts_user_question',
                              ['user_id', 'question_id', 'answered_at'], unique=False)


def downgrade():
    insp = sa.inspect(op.get_bind())
    if "english_grammar_categories" not in insp.get_table_names():
        return
    # Refuse rather than silently lose content or learners' answers: every table this migration changes must be
    # empty again (back up, then remove the grammar content and practice history) before going back.
    problems = [f"{t}: {n} row(s)" for t in CHANGED_TABLES if (n := _count(t))]
    if problems:
        raise RuntimeError("Downgrade would delete data (" + "; ".join(problems) + "). Back up and remove it "
                           "first. Nothing was changed.")

    with op.batch_alter_table('english_question_attempts', schema=None) as batch_op:
        batch_op.drop_index('ix_english_question_attempts_user_question')
        batch_op.drop_index('ix_english_question_attempts_user_answered')
        batch_op.drop_index(batch_op.f('ix_english_question_attempts_question_id'))
    op.drop_table('english_question_attempts')

    with op.batch_alter_table('english_quiz_attempts', schema=None) as batch_op:
        batch_op.add_column(sa.Column('topics_missed', sa.JSON(), nullable=True))
        batch_op.add_column(sa.Column('answers', sa.JSON(), nullable=True))
        batch_op.drop_constraint('fk_english_quiz_attempts_lesson_id', type_='foreignkey')
        batch_op.drop_index('ix_english_quiz_attempts_user_lesson')
        batch_op.drop_index(batch_op.f('ix_english_quiz_attempts_lesson_id'))
        batch_op.drop_constraint('ck_english_quiz_attempts_mode', type_='check')
        batch_op.drop_column('lesson_id')
        batch_op.drop_column('mode')

    with op.batch_alter_table('english_quiz_questions', schema=None) as batch_op:
        batch_op.drop_index('ix_english_quiz_questions_lesson_order')
        batch_op.drop_constraint('ck_english_quiz_questions_type', type_='check')
        batch_op.create_check_constraint('ck_english_quiz_questions_type', _in('type', OLD_TYPES))
        batch_op.drop_column('is_reviewed')
        batch_op.drop_column('order_index')

    with op.batch_alter_table('english_grammar_lessons', schema=None) as batch_op:
        batch_op.drop_constraint('fk_english_grammar_lessons_category_id', type_='foreignkey')
        batch_op.drop_index(batch_op.f('ix_english_grammar_lessons_category_id'))
        batch_op.drop_column('is_reviewed')
        batch_op.drop_column('forms')
        batch_op.drop_column('rules')
        batch_op.drop_column('category_id')

    with op.batch_alter_table('english_grammar_categories', schema=None) as batch_op:
        batch_op.drop_index('ix_english_grammar_categories_order')
    op.drop_table('english_grammar_categories')

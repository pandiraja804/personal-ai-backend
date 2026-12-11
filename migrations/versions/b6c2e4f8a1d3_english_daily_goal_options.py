"""english learner profile: daily word goal 5, 10, 20, 30 or 50

Only the check constraint ck_english_learner_profiles_goal on english_learner_profiles.daily_word_goal changes
(was IN (5, 10)). No column, table or row is changed: existing goals (5 or 10) stay valid.

The downgrade refuses while any learner has a goal of 20, 30 or 50, so it can never silently change a
learner's setting; set those profiles back to 5 or 10 first.

Revision ID: b6c2e4f8a1d3
Revises: d9e3b7a1c5f2
Create Date: 2026-12-11
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'b6c2e4f8a1d3'
down_revision = 'd9e3b7a1c5f2'
branch_labels = None
depends_on = None


OLD_GOALS = (5, 10)
NEW_GOALS = (5, 10, 20, 30, 50)
TABLE = 'english_learner_profiles'
NAME = 'ck_english_learner_profiles_goal'


def _in(values):
    return f"daily_word_goal IN ({', '.join(str(v) for v in values)})"


def upgrade():
    with op.batch_alter_table(TABLE, schema=None) as batch_op:
        batch_op.drop_constraint(NAME, type_='check')
        batch_op.create_check_constraint(NAME, _in(NEW_GOALS))


def downgrade():
    bind = op.get_bind()
    larger = bind.execute(sa.text(f"SELECT COUNT(*) FROM {TABLE} WHERE NOT ({_in(OLD_GOALS)})")).scalar()
    if larger:
        raise RuntimeError(f"{larger} learner profile(s) have a daily goal above 10; set them to 5 or 10 before "
                           "downgrading.")
    with op.batch_alter_table(TABLE, schema=None) as batch_op:
        batch_op.drop_constraint(NAME, type_='check')
        batch_op.create_check_constraint(NAME, _in(OLD_GOALS))

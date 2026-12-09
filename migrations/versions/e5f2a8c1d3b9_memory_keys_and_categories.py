"""personal memory: memory_key + confidence, new categories and the chat_auto source

Additive only; every existing memory row is kept unchanged:
  - memory_key  VARCHAR(100) NULL  stable identity of an extracted fact ("career:company"), so a changed
                fact updates (supersedes) the old one instead of adding a conflicting second memory
  - confidence  FLOAT NULL         extractor confidence 0..1 (NULL for memories the user wrote)
  - category CHECK widened: + personal_profile, project, decision
  - source CHECK widened:   + chat_auto (extracted automatically from chat)
  - PostgreSQL: UNIQUE (user_id, memory_key) among ACTIVE keyed rows (older versions stay as inactive history)

Each step checks the live schema first, so it is safe to re-run.

Revision ID: e5f2a8c1d3b9
Revises: c4d8a2e6f1b7
Create Date: 2026-12-09 12:00:00

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'e5f2a8c1d3b9'
down_revision = 'c4d8a2e6f1b7'
branch_labels = None
depends_on = None

OLD_CATEGORIES = ("preference", "career", "skill", "interest", "goal", "learning", "important_info", "other")
NEW_CATEGORIES = OLD_CATEGORIES + ("personal_profile", "project", "decision")
OLD_SOURCES = ("user", "chat_confirmed")
NEW_SOURCES = OLD_SOURCES + ("chat_auto",)
KEY_INDEX = "uq_personal_memories_user_key_active"


def _in(column, values):
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def _state():
    insp = sa.inspect(op.get_bind())
    columns = {c['name'] for c in insp.get_columns('personal_memories')}
    indexes = {i['name'] for i in insp.get_indexes('personal_memories')}
    checks = {c['name'] for c in insp.get_check_constraints('personal_memories')}
    return columns, indexes, checks


def _replace_check(batch_op, checks, name, column, values):
    if name in checks:
        batch_op.drop_constraint(name, type_='check')
    batch_op.create_check_constraint(name, _in(column, values))


def upgrade():
    pg = op.get_bind().dialect.name == 'postgresql'
    columns, indexes, checks = _state()
    with op.batch_alter_table('personal_memories', schema=None) as batch_op:
        if 'memory_key' not in columns:
            batch_op.add_column(sa.Column('memory_key', sa.String(length=100), nullable=True))
        if 'confidence' not in columns:
            batch_op.add_column(sa.Column('confidence', sa.Float(), nullable=True))
        _replace_check(batch_op, checks, 'ck_personal_memories_category', 'category', NEW_CATEGORIES)
        _replace_check(batch_op, checks, 'ck_personal_memories_source', 'source', NEW_SOURCES)
    if pg:
        op.execute(f"CREATE UNIQUE INDEX IF NOT EXISTS {KEY_INDEX} ON personal_memories (user_id, memory_key) "
                   "WHERE is_active AND memory_key IS NOT NULL")
    elif KEY_INDEX not in indexes:
        op.create_index('ix_personal_memories_user_key', 'personal_memories', ['user_id', 'memory_key'])


def downgrade():
    pg = op.get_bind().dialect.name == 'postgresql'
    # Rows using the new values would violate the old CHECKs: map them back instead of deleting them.
    op.execute("UPDATE personal_memories SET category = 'important_info' "
               "WHERE category IN ('personal_profile', 'project', 'decision')")
    op.execute("UPDATE personal_memories SET source = 'chat_confirmed' WHERE source = 'chat_auto'")
    if pg:
        op.execute(f"DROP INDEX IF EXISTS {KEY_INDEX}")
    columns, indexes, checks = _state()
    with op.batch_alter_table('personal_memories', schema=None) as batch_op:
        if 'ix_personal_memories_user_key' in indexes:
            batch_op.drop_index('ix_personal_memories_user_key')
        _replace_check(batch_op, checks, 'ck_personal_memories_category', 'category', OLD_CATEGORIES)
        _replace_check(batch_op, checks, 'ck_personal_memories_source', 'source', OLD_SOURCES)
        for column in ('confidence', 'memory_key'):
            if column in columns:
                batch_op.drop_column(column)

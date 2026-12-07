"""user username: optional unique login name on users

Additive only: one new nullable column plus a unique constraint. Existing rows and columns are
untouched (every existing user gets username NULL and can still log in by email).

Revision ID: 9b3e5f1a2c64
Revises: 7c2d9e4a1b35
Create Date: 2026-12-07 18:00:00

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '9b3e5f1a2c64'
down_revision = '7c2d9e4a1b35'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.add_column(sa.Column('username', sa.String(length=64), nullable=True))
        batch_op.create_unique_constraint('uq_users_username', ['username'])


def downgrade():
    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.drop_constraint('uq_users_username', type_='unique')
        batch_op.drop_column('username')

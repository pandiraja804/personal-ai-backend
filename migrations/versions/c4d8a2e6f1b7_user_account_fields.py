"""user account fields: uuid, role, is_verified, last_login_at + case-insensitive unique logins

Additive only. Existing rows, columns, constraints and every other table are untouched:
  - uuid           UUID, unique, NOT NULL (existing rows are back-filled with a random UUID)
  - role           VARCHAR(20) NOT NULL DEFAULT 'user', CHECK role IN ('user', 'admin')
                   (the existing admin login, if any, is set to 'admin')
  - is_verified    BOOLEAN NOT NULL DEFAULT false
  - last_login_at  TIMESTAMP NULL (naive UTC, like created_at / updated_at)
  - PostgreSQL: the users.id sequence is moved past MAX(id) (it lagged behind rows inserted with
    explicit ids, so the first new sign-up failed with a duplicate primary key).
  - PostgreSQL: UNIQUE indexes on lower(username) and lower(email). They make "Admin" and "admin"
    the same login name and serve the login lookup (WHERE lower(username) = ... OR lower(email) = ...).

Every step checks the live schema first, so running it against a database that already has some of
these objects (e.g. a manual hotfix) does not fail.

Revision ID: c4d8a2e6f1b7
Revises: 9b3e5f1a2c64
Create Date: 2026-12-08 18:00:00

"""
import os
import uuid

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'c4d8a2e6f1b7'
down_revision = '9b3e5f1a2c64'
branch_labels = None
depends_on = None

ROLE_CHECK = 'ck_users_role'
LOWER_INDEXES = {'uq_users_username_lower': 'username', 'uq_users_email_lower': 'email'}


def _state():
    insp = sa.inspect(op.get_bind())
    columns = {c['name'] for c in insp.get_columns('users')}
    indexes = {i['name'] for i in insp.get_indexes('users')}
    uniques = {u['name'] for u in insp.get_unique_constraints('users')}
    checks = {c['name'] for c in insp.get_check_constraints('users')}
    return columns, indexes | uniques, checks


def upgrade():
    bind = op.get_bind()
    pg = bind.dialect.name == 'postgresql'
    columns, indexes, checks = _state()

    with op.batch_alter_table('users', schema=None) as batch_op:
        if 'uuid' not in columns:
            batch_op.add_column(sa.Column('uuid', sa.Uuid(), nullable=True))
        if 'role' not in columns:
            batch_op.add_column(sa.Column('role', sa.String(length=20), server_default='user', nullable=False))
        if 'is_verified' not in columns:
            batch_op.add_column(sa.Column('is_verified', sa.Boolean(), server_default=sa.false(), nullable=False))
        if 'last_login_at' not in columns:
            batch_op.add_column(sa.Column('last_login_at', sa.DateTime(), nullable=True))

    # Back-fill uuid for existing rows, then make it NOT NULL + UNIQUE.
    if pg:
        op.execute("UPDATE users SET uuid = gen_random_uuid() WHERE uuid IS NULL")  # built in since PG 13
        op.execute("ALTER TABLE users ALTER COLUMN uuid SET DEFAULT gen_random_uuid()")
    else:
        users = sa.table('users', sa.column('id', sa.Integer), sa.column('uuid', sa.Uuid()))
        for (user_id,) in bind.execute(sa.select(users.c.id).where(users.c.uuid.is_(None))).fetchall():
            bind.execute(users.update().where(users.c.id == user_id).values(uuid=uuid.uuid4()))
    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.alter_column('uuid', existing_type=sa.Uuid(), nullable=False)
        if 'uq_users_uuid' not in indexes:
            batch_op.create_unique_constraint('uq_users_uuid', ['uuid'])
        if ROLE_CHECK not in checks:
            batch_op.create_check_constraint(ROLE_CHECK, "role IN ('user', 'admin')")
        if 'ix_users_role' not in indexes:
            batch_op.create_index('ix_users_role', ['role'], unique=False)

    # The default admin login (ADMIN_USERNAME, "admin" unless changed) is the administrator.
    admin = (os.getenv('ADMIN_USERNAME') or 'admin').strip().lower()
    bind.execute(sa.text("UPDATE users SET role = 'admin' WHERE lower(username) = :u AND role <> 'admin'"),
                 {'u': admin})

    if pg:
        # Rows copied with explicit ids (MySQL import, or the legacy "user 1" bootstrap) do not advance
        # the SERIAL sequence; the next INSERT would then collide with an existing id. Move it past
        # MAX(id). Never lowers it below a used id, and does nothing on an empty table.
        op.execute("SELECT setval(pg_get_serial_sequence('users', 'id'), MAX(id)) FROM users HAVING MAX(id) IS NOT NULL")
        for name, column in LOWER_INDEXES.items():
            # Fails loudly (and rolls back the whole migration) if two existing rows differ only in case;
            # the application always stored these lower-case, so that does not happen in practice.
            op.execute(f'CREATE UNIQUE INDEX IF NOT EXISTS {name} ON users (lower({column}))')


def downgrade():
    bind = op.get_bind()
    columns, indexes, checks = _state()
    if bind.dialect.name == 'postgresql':
        for name in LOWER_INDEXES:
            op.execute(f'DROP INDEX IF EXISTS {name}')
    with op.batch_alter_table('users', schema=None) as batch_op:
        if 'ix_users_role' in indexes:
            batch_op.drop_index('ix_users_role')
        if ROLE_CHECK in checks:
            batch_op.drop_constraint(ROLE_CHECK, type_='check')
        if 'uq_users_uuid' in indexes:
            batch_op.drop_constraint('uq_users_uuid', type_='unique')
        for column in ('last_login_at', 'is_verified', 'role', 'uuid'):
            if column in columns:
                batch_op.drop_column(column)

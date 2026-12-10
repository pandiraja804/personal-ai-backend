"""indexes on foreign-key columns that had none

Additive and idempotent: creates an index only when the column has no index yet (checked through the
inspector, so a database where one was added by hand is left alone). No table rewrite, no data change.

Revision ID: f7a3c9d2e8b4
Revises: e5f2a8c1d3b9
Create Date: 2026-12-10
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'f7a3c9d2e8b4'
down_revision = 'e5f2a8c1d3b9'
branch_labels = None
depends_on = None

# (table, column) -> index name (SQLAlchemy's default ix_<table>_<column>, matching index=True in the models)
INDEXES = (
    ("activity_logs", "schedule_item_id"),
    ("checkin_slots", "activity_log_id"),
    ("notifications", "slot_id"),
    ("schedule_plans", "document_id"),
    ("pending_actions", "session_id"),
)


def _name(table, column):
    return f"ix_{table}_{column}"


def _has_leading_index(insp, table, column):
    """True when some index (or unique constraint) already starts with this column."""
    for ix in insp.get_indexes(table):
        if ix.get("column_names") and ix["column_names"][0] == column:
            return True
    for uq in insp.get_unique_constraints(table):
        if uq.get("column_names") and uq["column_names"][0] == column:
            return True
    return False


def upgrade():
    insp = sa.inspect(op.get_bind())
    tables = set(insp.get_table_names())
    for table, column in INDEXES:
        if table in tables and not _has_leading_index(insp, table, column):
            op.create_index(_name(table, column), table, [column])


def downgrade():
    insp = sa.inspect(op.get_bind())
    tables = set(insp.get_table_names())
    for table, column in INDEXES:
        if table in tables and _name(table, column) in {ix["name"] for ix in insp.get_indexes(table)}:
            op.drop_index(_name(table, column), table_name=table)

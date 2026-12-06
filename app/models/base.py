"""Shared model mixins and serialization helpers."""
from datetime import date, datetime, time

from sqlalchemy import DateTime
from sqlalchemy.orm import Mapped, mapped_column

from ..extensions import db
from ..utils.datetime_utils import utcnow_naive


class TimestampMixin:
    """created_at / updated_at stored as naive UTC."""

    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow_naive, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow_naive, onupdate=utcnow_naive, nullable=False
    )


def ser(value):
    """Serialize date/time values for JSON. UTC datetimes get a 'Z' suffix."""
    if isinstance(value, datetime):
        return value.isoformat(timespec="seconds") + "Z"
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, time):
        return value.strftime("%H:%M")
    return value


def in_check(column: str, values) -> str:
    """Build a SQL CHECK expression restricting a column to allowed values."""
    quoted = ", ".join(f"'{v}'" for v in values)
    return f"{column} IN ({quoted})"


__all__ = ["db", "TimestampMixin", "ser", "in_check"]

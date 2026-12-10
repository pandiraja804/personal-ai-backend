from datetime import datetime

from sqlalchemy import JSON, CheckConstraint, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from .base import TimestampMixin, db, in_check, ser

NOTIFICATION_TYPES = (
    "daily_goal_prompt", "hourly_checkin_prompt", "daily_closure", "daily_report", "missed_checkin_recovery",
)
NOTIFICATION_STATUSES = ("unread", "read", "dismissed")


class Notification(TimestampMixin, db.Model):
    """Notification history. `dedupe_key` (unique) guarantees one notification per event even across restarts."""

    __tablename__ = "notifications"
    __table_args__ = (
        CheckConstraint(in_check("notification_type", NOTIFICATION_TYPES), name="ck_notifications_type"),
        CheckConstraint(in_check("status", NOTIFICATION_STATUSES), name="ck_notifications_status"),
        Index("ix_notifications_user_status", "user_id", "status", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    notification_type: Mapped[str] = mapped_column(String(40), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    payload: Mapped[dict | None] = mapped_column(JSON)
    dedupe_key: Mapped[str] = mapped_column(String(150), unique=True, nullable=False)
    slot_id: Mapped[int | None] = mapped_column(ForeignKey("checkin_slots.id", ondelete="SET NULL"), index=True)
    status: Mapped[str] = mapped_column(String(20), default="unread", nullable=False)
    read_at: Mapped[datetime | None] = mapped_column(DateTime)

    def to_dict(self):
        return {
            "id": self.id, "type": self.notification_type, "title": self.title, "message": self.message,
            "payload": self.payload or {}, "slot_id": self.slot_id, "status": self.status,
            "read_at": ser(self.read_at), "created_at": ser(self.created_at),
        }

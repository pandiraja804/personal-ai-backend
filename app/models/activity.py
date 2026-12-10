from datetime import date, datetime, time

from sqlalchemy import (JSON, Boolean, CheckConstraint, Date, DateTime, Float, ForeignKey, Index, Integer, String,
                        Text, Time, UniqueConstraint)
from sqlalchemy.orm import Mapped, mapped_column

from .base import TimestampMixin, db, in_check, ser

# Canonical activity categories (stored as these keys).
ACTIVITY_CATEGORIES = (
    "productive_work", "learning", "distraction", "break", "personal_activity", "unclassified", "missed_checkin",
)
CATEGORY_LABELS = {
    "productive_work": "Productive Work", "learning": "Learning", "distraction": "Distraction",
    "break": "Break", "personal_activity": "Personal Activity", "unclassified": "Unclassified",
    "missed_checkin": "Missed Check-in",
}
CLASSIFICATION_SOURCES = ("ai", "user", "system", "fallback")
GOAL_STATUSES = ("pending", "achieved", "partial", "not_achieved")
SLOT_TYPES = ("daily_goal", "hourly", "closure")
SLOT_STATUSES = ("pending", "prompted", "completed", "missed")


class DailyGoal(TimestampMixin, db.Model):
    __tablename__ = "daily_goals"
    __table_args__ = (
        CheckConstraint(in_check("status", GOAL_STATUSES), name="ck_daily_goals_status"),
        CheckConstraint("priority BETWEEN 1 AND 5", name="ck_daily_goals_priority"),
        Index("ix_daily_goals_user_date", "user_id", "goal_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    goal_date: Mapped[date] = mapped_column(Date, nullable=False)
    goal_text: Mapped[str] = mapped_column(String(500), nullable=False)
    priority: Mapped[int] = mapped_column(Integer, default=3, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False)
    source: Mapped[str] = mapped_column(String(20), default="api", nullable=False)

    def to_dict(self):
        return {
            "id": self.id, "date": ser(self.goal_date), "goal": self.goal_text, "priority": self.priority,
            "status": self.status, "source": self.source, "created_at": ser(self.created_at),
        }


class ActivityLog(TimestampMixin, db.Model):
    """What the user actually did during a local time interval.

    One row per (user, date, start_time) prevents duplicate check-ins. Corrections update the
    row in place and append the previous values to `revision_history`, so history is never lost.
    """

    __tablename__ = "activity_logs"
    __table_args__ = (
        UniqueConstraint("user_id", "activity_date", "start_time", name="uq_activity_logs_user_slot"),
        CheckConstraint(in_check("category", ACTIVITY_CATEGORIES), name="ck_activity_logs_category"),
        CheckConstraint(in_check("classification_source", CLASSIFICATION_SOURCES), name="ck_activity_logs_source"),
        CheckConstraint("end_time > start_time", name="ck_activity_logs_time_order"),
        Index("ix_activity_logs_user_date", "user_id", "activity_date"),
        Index("ix_activity_logs_user_category", "user_id", "category"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    activity_date: Mapped[date] = mapped_column(Date, nullable=False)
    start_time: Mapped[time] = mapped_column(Time, nullable=False)
    end_time: Mapped[time] = mapped_column(Time, nullable=False)
    user_response: Mapped[str | None] = mapped_column(Text)
    category: Mapped[str] = mapped_column(String(30), nullable=False)
    ai_description: Mapped[str | None] = mapped_column(String(500))
    ai_confidence: Mapped[float | None] = mapped_column(Float)
    classification_source: Mapped[str] = mapped_column(String(20), nullable=False)
    schedule_item_id: Mapped[int | None] = mapped_column(ForeignKey("schedule_items.id", ondelete="SET NULL"), index=True)
    matches_plan: Mapped[bool | None] = mapped_column(Boolean)
    is_corrected: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    revision_history: Mapped[list | None] = mapped_column(JSON)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime)

    def to_dict(self):
        return {
            "id": self.id, "date": ser(self.activity_date), "start_time": ser(self.start_time),
            "end_time": ser(self.end_time), "user_response": self.user_response, "category": self.category,
            "category_label": CATEGORY_LABELS.get(self.category, self.category),
            "ai_description": self.ai_description, "ai_confidence": self.ai_confidence,
            "classification_source": self.classification_source, "schedule_item_id": self.schedule_item_id,
            "matches_plan": self.matches_plan, "is_corrected": self.is_corrected,
            "revision_history": self.revision_history or [], "submitted_at": ser(self.submitted_at),
            "updated_at": ser(self.updated_at),
        }


class CheckinSlot(TimestampMixin, db.Model):
    """Persistent scheduler state: one row per expected prompt. Survives restarts."""

    __tablename__ = "checkin_slots"
    __table_args__ = (
        UniqueConstraint("user_id", "slot_date", "slot_type", "start_time", name="uq_checkin_slots_user_slot"),
        CheckConstraint(in_check("slot_type", SLOT_TYPES), name="ck_checkin_slots_type"),
        CheckConstraint(in_check("status", SLOT_STATUSES), name="ck_checkin_slots_status"),
        Index("ix_checkin_slots_user_date_status", "user_id", "slot_date", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    slot_date: Mapped[date] = mapped_column(Date, nullable=False)
    slot_type: Mapped[str] = mapped_column(String(20), nullable=False)
    start_time: Mapped[time] = mapped_column(Time, nullable=False)
    end_time: Mapped[time] = mapped_column(Time, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False)
    prompted_at: Mapped[datetime | None] = mapped_column(DateTime)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime)
    recovered: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    activity_log_id: Mapped[int | None] = mapped_column(ForeignKey("activity_logs.id", ondelete="SET NULL"), index=True)

    def to_dict(self):
        return {
            "id": self.id, "date": ser(self.slot_date), "slot_type": self.slot_type,
            "start_time": ser(self.start_time), "end_time": ser(self.end_time), "status": self.status,
            "prompted_at": ser(self.prompted_at), "completed_at": ser(self.completed_at),
            "recovered": self.recovered, "activity_log_id": self.activity_log_id,
        }

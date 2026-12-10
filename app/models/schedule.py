from datetime import date, datetime, time

from sqlalchemy import (JSON, BigInteger, Boolean, CheckConstraint, Date, DateTime, ForeignKey, Index, Integer, String,
                        Text, Time, UniqueConstraint)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..utils.datetime_utils import utcnow_naive
from .base import TimestampMixin, db, in_check, ser

DOCUMENT_STATUSES = ("uploaded", "extracted", "approved", "rejected", "failed")
ITEM_STATUSES = ("planned", "completed", "skipped", "cancelled")
CHANGE_TYPES = ("create", "update", "delete", "restore")
CHANGE_SOURCES = ("api", "chat", "system")


class UploadedDocument(TimestampMixin, db.Model):
    __tablename__ = "uploaded_documents"
    __table_args__ = (
        UniqueConstraint("user_id", "file_hash", name="uq_uploaded_documents_user_hash"),
        CheckConstraint(in_check("status", DOCUMENT_STATUSES), name="ck_uploaded_documents_status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    stored_filename: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    file_type: Mapped[str] = mapped_column(String(10), nullable=False)
    file_size: Mapped[int] = mapped_column(BigInteger, nullable=False)
    file_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="uploaded", nullable=False)
    extraction_method: Mapped[str | None] = mapped_column(String(20))
    extracted_data: Mapped[dict | None] = mapped_column(JSON)
    error_message: Mapped[str | None] = mapped_column(Text)

    def to_dict(self, include_preview: bool = False):
        d = {
            "id": self.id, "original_filename": self.original_filename, "file_type": self.file_type,
            "file_size": self.file_size, "status": self.status, "extraction_method": self.extraction_method,
            "error_message": self.error_message, "created_at": ser(self.created_at),
        }
        if include_preview:
            d["preview"] = self.extracted_data
        return d


class SchedulePlan(TimestampMixin, db.Model):
    __tablename__ = "schedule_plans"
    __table_args__ = (Index("ix_schedule_plans_user_dates", "user_id", "start_date", "end_date"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    document_id: Mapped[int | None] = mapped_column(ForeignKey("uploaded_documents.id", ondelete="SET NULL"), index=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    source: Mapped[str] = mapped_column(String(20), default="upload", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    items = relationship("ScheduleItem", back_populates="plan", cascade="all, delete-orphan", passive_deletes=True)

    def to_dict(self, item_count: int | None = None):
        d = {
            "id": self.id, "title": self.title, "document_id": self.document_id,
            "start_date": ser(self.start_date), "end_date": ser(self.end_date), "source": self.source,
            "is_active": self.is_active, "created_at": ser(self.created_at),
        }
        if item_count is not None:
            d["item_count"] = item_count
        return d


class ScheduleItem(TimestampMixin, db.Model):
    """A planned block. original_* columns are immutable; the unprefixed columns are the current revision."""

    __tablename__ = "schedule_items"
    __table_args__ = (
        CheckConstraint(in_check("status", ITEM_STATUSES), name="ck_schedule_items_status"),
        CheckConstraint("end_time > start_time", name="ck_schedule_items_time_order"),
        Index("ix_schedule_items_user_date_start", "user_id", "schedule_date", "start_time"),
        UniqueConstraint("plan_id", "original_date", "original_start_time", "original_activity",
                         name="uq_schedule_items_plan_original"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("schedule_plans.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)

    original_date: Mapped[date] = mapped_column(Date, nullable=False)
    original_start_time: Mapped[time] = mapped_column(Time, nullable=False)
    original_end_time: Mapped[time] = mapped_column(Time, nullable=False)
    original_activity: Mapped[str] = mapped_column(String(255), nullable=False)

    schedule_date: Mapped[date] = mapped_column(Date, nullable=False)
    start_time: Mapped[time] = mapped_column(Time, nullable=False)
    end_time: Mapped[time] = mapped_column(Time, nullable=False)
    activity: Mapped[str] = mapped_column(String(255), nullable=False)
    notes: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="planned", nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)

    plan = relationship("SchedulePlan", back_populates="items")
    changes = relationship("ScheduleChange", back_populates="item", cascade="all, delete-orphan",
                           passive_deletes=True, order_by="ScheduleChange.id")

    @property
    def is_revised(self) -> bool:
        return self.version > 1

    def to_dict(self, include_original: bool = True):
        d = {
            "id": self.id, "plan_id": self.plan_id, "date": ser(self.schedule_date),
            "start_time": ser(self.start_time), "end_time": ser(self.end_time), "activity": self.activity,
            "notes": self.notes, "status": self.status, "version": self.version, "is_revised": self.is_revised,
        }
        if include_original:
            d["original"] = {
                "date": ser(self.original_date), "start_time": ser(self.original_start_time),
                "end_time": ser(self.original_end_time), "activity": self.original_activity,
            }
        return d


class ScheduleChange(db.Model):
    __tablename__ = "schedule_changes"
    __table_args__ = (
        CheckConstraint(in_check("change_type", CHANGE_TYPES), name="ck_schedule_changes_type"),
        CheckConstraint(in_check("source", CHANGE_SOURCES), name="ck_schedule_changes_source"),
        Index("ix_schedule_changes_user_created", "user_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("schedule_items.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    change_type: Mapped[str] = mapped_column(String(20), nullable=False)
    old_values: Mapped[dict | None] = mapped_column(JSON)
    new_values: Mapped[dict | None] = mapped_column(JSON)
    reason: Mapped[str | None] = mapped_column(String(500))
    source: Mapped[str] = mapped_column(String(20), default="api", nullable=False)
    version_after: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow_naive, nullable=False)

    item = relationship("ScheduleItem", back_populates="changes")

    def to_dict(self):
        return {
            "id": self.id, "item_id": self.item_id, "change_type": self.change_type,
            "old_values": self.old_values, "new_values": self.new_values, "reason": self.reason,
            "source": self.source, "version_after": self.version_after, "created_at": ser(self.created_at),
        }

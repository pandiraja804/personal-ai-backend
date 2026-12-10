from datetime import datetime

from sqlalchemy import JSON, Boolean, CheckConstraint, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..utils.datetime_utils import utcnow_naive
from .base import TimestampMixin, db, in_check, ser

MESSAGE_ROLES = ("user", "assistant", "system")
PENDING_ACTION_STATUSES = ("pending", "confirmed", "cancelled", "expired")


class ChatSession(TimestampMixin, db.Model):
    __tablename__ = "chat_sessions"
    __table_args__ = (Index("ix_chat_sessions_user_last", "user_id", "last_message_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    title: Mapped[str] = mapped_column(String(200), default="New conversation", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    last_message_at: Mapped[datetime | None] = mapped_column(DateTime)

    messages = relationship("ChatMessage", back_populates="session", cascade="all, delete-orphan",
                            passive_deletes=True, order_by="ChatMessage.id")

    def to_dict(self, message_count: int | None = None):
        d = {
            "id": self.id, "user_id": self.user_id, "title": self.title, "is_active": self.is_active,
            "last_message_at": ser(self.last_message_at), "created_at": ser(self.created_at),
        }
        if message_count is not None:
            d["message_count"] = message_count
        return d


class ChatMessage(db.Model):
    __tablename__ = "chat_messages"
    __table_args__ = (
        CheckConstraint(in_check("role", MESSAGE_ROLES), name="ck_chat_messages_role"),
        Index("ix_chat_messages_session_created", "session_id", "created_at"),
        Index("ix_chat_messages_user_created", "user_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_id: Mapped[int] = mapped_column(ForeignKey("chat_sessions.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    role: Mapped[str] = mapped_column(String(20), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    intent: Mapped[str | None] = mapped_column(String(40))
    language: Mapped[str | None] = mapped_column(String(10))
    meta: Mapped[dict | None] = mapped_column("metadata", JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow_naive, nullable=False)

    session = relationship("ChatSession", back_populates="messages")

    def to_dict(self):
        return {
            "id": self.id, "session_id": self.session_id, "role": self.role, "content": self.content,
            "intent": self.intent, "language": self.language, "metadata": self.meta or {},
            "created_at": ser(self.created_at),
        }


class PendingAction(TimestampMixin, db.Model):
    """An AI-proposed change waiting for explicit user confirmation."""

    __tablename__ = "pending_actions"
    __table_args__ = (
        CheckConstraint(in_check("status", PENDING_ACTION_STATUSES), name="ck_pending_actions_status"),
        Index("ix_pending_actions_user_status", "user_id", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    session_id: Mapped[int | None] = mapped_column(ForeignKey("chat_sessions.id", ondelete="CASCADE"), index=True)
    action_type: Mapped[str] = mapped_column(String(40), nullable=False)
    payload: Mapped[dict] = mapped_column(JSON, nullable=False)
    summary: Mapped[str] = mapped_column(String(500), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime)

    def to_dict(self):
        return {
            "id": self.id, "action_type": self.action_type, "payload": self.payload, "summary": self.summary,
            "status": self.status, "expires_at": ser(self.expires_at), "resolved_at": ser(self.resolved_at),
            "created_at": ser(self.created_at),
        }

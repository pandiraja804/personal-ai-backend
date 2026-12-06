from sqlalchemy import JSON, Boolean, CheckConstraint, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from .base import TimestampMixin, db, in_check, ser

MEMORY_CATEGORIES = (
    "preference", "career", "skill", "interest", "goal", "learning", "important_info", "other",
)
MEMORY_SOURCES = ("user", "chat_confirmed")


class PersonalMemory(TimestampMixin, db.Model):
    """User-controlled long-term facts. Only created explicitly (API or confirmed chat request).

    Designed so that a future vector store (e.g. ChromaDB) can index rows by `id` without schema changes.
    """

    __tablename__ = "personal_memories"
    __table_args__ = (
        CheckConstraint(in_check("category", MEMORY_CATEGORIES), name="ck_personal_memories_category"),
        CheckConstraint(in_check("source", MEMORY_SOURCES), name="ck_personal_memories_source"),
        CheckConstraint("importance BETWEEN 1 AND 5", name="ck_personal_memories_importance"),
        Index("ix_personal_memories_user_category", "user_id", "category"),
        Index("ix_personal_memories_user_active", "user_id", "is_active"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    category: Mapped[str] = mapped_column(String(30), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    importance: Mapped[int] = mapped_column(Integer, default=3, nullable=False)
    tags: Mapped[list | None] = mapped_column(JSON)
    source: Mapped[str] = mapped_column(String(20), default="user", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    def to_dict(self):
        return {
            "id": self.id, "category": self.category, "title": self.title, "content": self.content,
            "importance": self.importance, "tags": self.tags or [], "source": self.source,
            "is_active": self.is_active, "created_at": ser(self.created_at), "updated_at": ser(self.updated_at),
        }

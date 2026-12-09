from sqlalchemy import JSON, Boolean, CheckConstraint, Float, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from .base import TimestampMixin, db, in_check, ser

# personal_profile .. decision map to PERSONAL_PROFILE, CAREER, TECHNICAL_SKILLS (skill), PROJECTS, LEARNING,
# GOALS, PREFERENCES, IMPORTANT_DECISIONS; interest / important_info / other are the original extra categories.
MEMORY_CATEGORIES = (
    "personal_profile", "career", "skill", "project", "learning", "goal", "preference", "decision",
    "interest", "important_info", "other",
)
# user: written on the Personal Memory page / API; chat_confirmed: "remember that ..." in chat;
# chat_auto: extracted automatically from a chat message (app/services/memory_extraction.py).
MEMORY_SOURCES = ("user", "chat_confirmed", "chat_auto")


class PersonalMemory(TimestampMixin, db.Model):
    """Long-term facts about the user: written by the user, saved on request in chat, or extracted from chat.

    `memory_key` identifies an extracted fact ("career:company"): at most one ACTIVE row per (user, key);
    when the fact changes, the old row is kept inactive as history and a new active row is added.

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
    memory_key: Mapped[str | None] = mapped_column(String(100))
    confidence: Mapped[float | None] = mapped_column(Float)

    def to_dict(self):
        return {
            "id": self.id, "category": self.category, "title": self.title, "content": self.content,
            "importance": self.importance, "tags": self.tags or [], "source": self.source,
            "is_active": self.is_active, "memory_key": self.memory_key, "confidence": self.confidence,
            "created_at": ser(self.created_at), "updated_at": ser(self.updated_at),
        }

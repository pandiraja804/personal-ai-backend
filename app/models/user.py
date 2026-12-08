import uuid as uuid_lib
from datetime import datetime

from sqlalchemy import JSON, Boolean, CheckConstraint, DateTime, ForeignKey, Integer, String, Text, Uuid, false
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .base import TimestampMixin, db, in_check, ser

LANGUAGES = ("en", "ta", "auto")
ROLES = ("user", "admin")


class User(TimestampMixin, db.Model):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint(in_check("preferred_language", LANGUAGES), name="ck_users_language"),
        CheckConstraint(in_check("role", ROLES), name="ck_users_role"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # Stable public identifier (never reused, safe to expose); `id` stays the internal key.
    uuid: Mapped[uuid_lib.UUID] = mapped_column(Uuid, unique=True, nullable=False, default=uuid_lib.uuid4)
    # Display / full name. Exposed in the API as both "name" and "full_name".
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    email: Mapped[str | None] = mapped_column(String(255), unique=True)
    # Optional login name (stored lower-case), e.g. "admin". Users can sign in with username or email.
    username: Mapped[str | None] = mapped_column(String(64), unique=True)
    preferred_language: Mapped[str] = mapped_column(String(10), default="auto", nullable=False)
    timezone: Mapped[str] = mapped_column(String(64), default="Asia/Kolkata", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False, index=True)
    # Login credentials (never serialized). NULL = this user cannot log in until a password is set.
    password_hash: Mapped[str | None] = mapped_column(String(255))
    # Bumped on logout / password change: every token issued with an older version is rejected.
    token_version: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    role: Mapped[str] = mapped_column(String(20), default="user", server_default="user", nullable=False, index=True)
    # No e-mail verification flow exists yet; reserved so one can be added without a migration.
    is_verified: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false(), nullable=False)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime)  # naive UTC

    profile = relationship("UserProfile", back_populates="user", uselist=False,
                           cascade="all, delete-orphan", passive_deletes=True)

    def to_dict(self):
        return {
            "id": self.id, "uuid": str(self.uuid) if self.uuid else None,
            "username": self.username, "email": self.email, "full_name": self.name, "name": self.name,
            "role": self.role, "is_active": self.is_active, "is_verified": self.is_verified,
            "preferred_language": self.preferred_language, "timezone": self.timezone,
            "created_at": ser(self.created_at), "last_login_at": ser(self.last_login_at),
        }


class UserProfile(TimestampMixin, db.Model):
    """Structured, user-controlled profile (one per user)."""

    __tablename__ = "user_profiles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True, nullable=False)
    full_name: Mapped[str | None] = mapped_column(String(150))
    occupation: Mapped[str | None] = mapped_column(String(150))
    career_summary: Mapped[str | None] = mapped_column(Text)
    bio: Mapped[str | None] = mapped_column(Text)
    skills: Mapped[list | None] = mapped_column(JSON)
    interests: Mapped[list | None] = mapped_column(JSON)
    personal_goals: Mapped[list | None] = mapped_column(JSON)
    learning_interests: Mapped[list | None] = mapped_column(JSON)
    preferences: Mapped[dict | None] = mapped_column(JSON)

    user = relationship("User", back_populates="profile")

    EDITABLE_TEXT = ("full_name", "occupation", "career_summary", "bio")
    EDITABLE_LISTS = ("skills", "interests", "personal_goals", "learning_interests")

    def to_dict(self):
        return {
            "user_id": self.user_id, "full_name": self.full_name, "occupation": self.occupation,
            "career_summary": self.career_summary, "bio": self.bio,
            "skills": self.skills or [], "interests": self.interests or [],
            "personal_goals": self.personal_goals or [], "learning_interests": self.learning_interests or [],
            "preferences": self.preferences or {}, "updated_at": ser(self.updated_at),
        }

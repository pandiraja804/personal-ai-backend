from datetime import date, datetime

from sqlalchemy import JSON, CheckConstraint, Date, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from .base import TimestampMixin, db, in_check, ser

PERIOD_TYPES = ("daily", "weekly", "monthly")


class DailySummary(TimestampMixin, db.Model):
    """Measured daily metrics (minutes) + separately stored AI feedback."""

    __tablename__ = "daily_summaries"
    __table_args__ = (UniqueConstraint("user_id", "summary_date", name="uq_daily_summaries_user_date"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    summary_date: Mapped[date] = mapped_column(Date, nullable=False)

    productive_minutes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    learning_minutes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    distraction_minutes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    break_minutes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    personal_minutes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    unclassified_minutes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    tracked_minutes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    missed_checkins: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    missed_minutes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    planned_items_total: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    planned_items_completed: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    planned_items_incomplete: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    planned_items_unknown: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    adherence_percent: Mapped[float | None] = mapped_column(Float)

    plan_vs_actual: Mapped[list | None] = mapped_column(JSON)
    goals_snapshot: Mapped[list | None] = mapped_column(JSON)
    ai_feedback: Mapped[str | None] = mapped_column(Text)
    ai_recommendations: Mapped[list | None] = mapped_column(JSON)
    generated_at: Mapped[datetime | None] = mapped_column(DateTime)

    def to_dict(self):
        return {
            "date": ser(self.summary_date),
            "measured": {
                "minutes": {
                    "productive_work": self.productive_minutes, "learning": self.learning_minutes,
                    "distraction": self.distraction_minutes, "break": self.break_minutes,
                    "personal_activity": self.personal_minutes, "unclassified": self.unclassified_minutes,
                    "tracked_total": self.tracked_minutes,
                },
                "missed_checkins": self.missed_checkins,
                "missed_minutes_not_counted": self.missed_minutes,
                "planned_tasks": {
                    "total": self.planned_items_total, "completed": self.planned_items_completed,
                    "incomplete": self.planned_items_incomplete, "no_data": self.planned_items_unknown,
                },
                "schedule_adherence_percent": self.adherence_percent,
                "plan_vs_actual": self.plan_vs_actual or [],
                "goals": self.goals_snapshot or [],
            },
            "ai_generated": {"feedback": self.ai_feedback, "recommendations": self.ai_recommendations or []},
            "generated_at": ser(self.generated_at),
        }


class ProductivityScore(TimestampMixin, db.Model):
    """Aggregated period metrics. `focus_ratio` is a deterministic measured ratio, never AI-invented."""

    __tablename__ = "productivity_scores"
    __table_args__ = (
        UniqueConstraint("user_id", "period_type", "period_start", name="uq_productivity_scores_period"),
        CheckConstraint(in_check("period_type", PERIOD_TYPES), name="ck_productivity_scores_period"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    period_type: Mapped[str] = mapped_column(String(10), nullable=False)
    period_start: Mapped[date] = mapped_column(Date, nullable=False)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)
    focus_ratio: Mapped[float | None] = mapped_column(Float)
    adherence_percent: Mapped[float | None] = mapped_column(Float)
    days_with_data: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    metrics: Mapped[dict | None] = mapped_column(JSON)
    ai_summary: Mapped[str | None] = mapped_column(Text)

    def to_dict(self):
        return {
            "period_type": self.period_type, "period_start": ser(self.period_start),
            "period_end": ser(self.period_end), "focus_ratio_percent": self.focus_ratio,
            "adherence_percent": self.adherence_percent, "days_with_data": self.days_with_data,
            "metrics": self.metrics or {}, "ai_summary": self.ai_summary, "updated_at": ser(self.updated_at),
        }

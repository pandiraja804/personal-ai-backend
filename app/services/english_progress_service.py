"""English Learning Assistant: learner profile and daily streak.

The profile (level, daily word goal, explanation language) is created on first use with defaults.
Streaks are counted in the user's own timezone (datetime_utils.today_local uses the per-user zone),
so learning at 11 PM in the user's evening counts for that day, not the server's.
"""
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from ..extensions import db
from ..models.english import DAILY_WORD_GOALS, EXPLANATION_LANGUAGES, LEVELS, EnglishLearnerProfile
from ..utils.datetime_utils import today_local
from ..utils.errors import ValidationError

PROFILE_FIELDS = ("level", "daily_word_goal", "explanation_language")


def get_profile(user_id: int) -> EnglishLearnerProfile:
    profile = db.session.scalar(select(EnglishLearnerProfile).where(EnglishLearnerProfile.user_id == user_id))
    if profile is None:
        # The page loads several English endpoints at once and each may create the profile on a first visit:
        # insert in a savepoint and, if a parallel request won the race, use the row it created.
        try:
            with db.session.begin_nested():
                profile = EnglishLearnerProfile(user_id=user_id, level="beginner", daily_word_goal=5,
                                                explanation_language="tamil", current_streak=0, longest_streak=0)
                db.session.add(profile)
            db.session.commit()
        except IntegrityError:
            profile = db.session.scalar(select(EnglishLearnerProfile).where(EnglishLearnerProfile.user_id == user_id))
            if profile is None:
                raise
    return profile


def effective_streak(profile: EnglishLearnerProfile, today: date | None = None) -> int:
    """The stored streak only counts while it is unbroken: active today or yesterday."""
    today = today or today_local()
    if profile.last_active_date and profile.last_active_date >= today - timedelta(days=1):
        return profile.current_streak
    return 0


def profile_dict(user_id: int) -> dict:
    profile = get_profile(user_id)
    d = profile.to_dict()
    d["current_streak"] = effective_streak(profile)
    d["options"] = {"level": list(LEVELS), "daily_word_goal": list(DAILY_WORD_GOALS),
                    "explanation_language": list(EXPLANATION_LANGUAGES)}
    return d


def update_profile(user_id: int, data: dict) -> dict:
    unknown = sorted(set(data) - set(PROFILE_FIELDS))
    if unknown:
        raise ValidationError(f"Unknown field(s): {', '.join(unknown)}. Allowed: {', '.join(PROFILE_FIELDS)}.")
    if not data:
        raise ValidationError(f"Nothing to update. Allowed fields: {', '.join(PROFILE_FIELDS)}.")
    changes = {}
    if "level" in data:
        if data["level"] not in LEVELS:
            raise ValidationError(f"'level' must be one of: {', '.join(LEVELS)}.")
        changes["level"] = data["level"]
    if "daily_word_goal" in data:
        goal = data["daily_word_goal"]
        if isinstance(goal, bool) or goal not in DAILY_WORD_GOALS:
            raise ValidationError(f"'daily_word_goal' must be one of: {', '.join(map(str, DAILY_WORD_GOALS))}.")
        changes["daily_word_goal"] = int(goal)
    if "explanation_language" in data:
        if data["explanation_language"] not in EXPLANATION_LANGUAGES:
            raise ValidationError(f"'explanation_language' must be one of: {', '.join(EXPLANATION_LANGUAGES)}.")
        changes["explanation_language"] = data["explanation_language"]
    profile = get_profile(user_id)
    for k, v in changes.items():
        setattr(profile, k, v)
    db.session.commit()
    return profile_dict(user_id)


def record_activity(user_id: int, today: date | None = None) -> EnglishLearnerProfile:
    """Count today towards the streak (called by learning actions: a word learned, a lesson, a quiz, a
    practice message). Idempotent within a day."""
    today = today or today_local()
    profile = get_profile(user_id)
    last = profile.last_active_date
    if last == today:
        return profile
    if last is not None and last > today:  # clock/timezone moved backwards: never inflate the streak
        return profile
    profile.current_streak = profile.current_streak + 1 if last == today - timedelta(days=1) else 1
    profile.longest_streak = max(profile.longest_streak, profile.current_streak)
    profile.last_active_date = today
    db.session.commit()
    return profile

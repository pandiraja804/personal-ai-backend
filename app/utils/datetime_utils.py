"""Timezone helpers. All business "now" logic goes through here.

Convention:
- Audit timestamps (created_at/updated_at) are stored as naive UTC DATETIME.
- Plan/activity data is stored as local wall-clock DATE + TIME in the USER's timezone
  (users.timezone, default Asia/Kolkata), which is how a person reads a schedule.

Which timezone get_tz() returns:
  1. an explicit user_timezone(...) block (the scheduler processes each user in their own zone),
  2. inside an API request: the signed-in user's users.timezone,
  3. otherwise the configured TIMEZONE (server default).
"""
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date, datetime, time, timedelta, timezone
from functools import lru_cache
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError, available_timezones

from flask import current_app, has_app_context, has_request_context, request

DEFAULT_TZ = "Asia/Kolkata"

# Tests can override "now" by setting this to a timezone-aware datetime.
_frozen_now: datetime | None = None

_override: ContextVar[str | None] = ContextVar("pai_user_timezone", default=None)
_REQUEST_TZ_KEY = "pai.user_timezone"
# Requests that run without a signed-in user (or must not resolve one): server default timezone.
_PUBLIC_BLUEPRINTS = {"auth", "health"}


@lru_cache(maxsize=1)
def valid_timezones() -> frozenset[str]:
    return frozenset(available_timezones())


def is_valid_timezone(name: object) -> bool:
    return isinstance(name, str) and name in valid_timezones()


@lru_cache(maxsize=256)
def _zone(name: str) -> ZoneInfo | None:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return None


def default_tz_name() -> str:
    return current_app.config.get("TIMEZONE", DEFAULT_TZ) if has_app_context() else DEFAULT_TZ


@contextmanager
def user_timezone(name: str | None):
    """Run a block in a user's timezone (e.g. the scheduler processing one user)."""
    token = _override.set(name)
    try:
        yield
    finally:
        _override.reset(token)


def _request_user_tz() -> str | None:
    """The signed-in user's timezone for this request; None when there is no user (public endpoints,
    missing/invalid login). Never raises: the route itself reports authentication errors."""
    if not has_request_context():
        return None
    cached = request.environ.get(_REQUEST_TZ_KEY)
    if cached is not None:
        return cached or None
    if request.blueprint in _PUBLIC_BLUEPRINTS or request.blueprint is None:
        return None
    try:
        from .current_user import get_current_user
        name = get_current_user().timezone
    except Exception:  # not signed in / unknown user: the route raises the proper error itself
        return None
    request.environ[_REQUEST_TZ_KEY] = name or ""
    return name


def get_tz() -> ZoneInfo:
    for name in (_override.get(), _request_user_tz()):
        if name:
            zone = _zone(name)
            if zone is not None:
                return zone
    return _zone(default_tz_name()) or ZoneInfo(DEFAULT_TZ)


def freeze_now(value: datetime | None) -> None:
    """Test hook: freeze local time. Pass None to unfreeze."""
    global _frozen_now
    _frozen_now = value


def now_local() -> datetime:
    if _frozen_now is not None:
        return _frozen_now.astimezone(get_tz())
    return datetime.now(get_tz())


def today_local() -> date:
    return now_local().date()


def utcnow_naive() -> datetime:
    # Follows the frozen test clock too, so stored created_at values agree with now_local() in tests
    # (otherwise date-window queries depend on the real date the suite runs on).
    if _frozen_now is not None:
        return _frozen_now.astimezone(timezone.utc).replace(tzinfo=None)
    return datetime.now(timezone.utc).replace(tzinfo=None)


def utc_naive_to_local(value: datetime) -> datetime:
    """A stored UTC-naive audit timestamp (created_at, ...) as a local wall-clock datetime."""
    return value.replace(tzinfo=timezone.utc).astimezone(get_tz())


def combine_local(d: date, t: time) -> datetime:
    return datetime.combine(d, t, tzinfo=get_tz())


def minutes_between(start: time, end: time) -> int:
    s = start.hour * 60 + start.minute
    e = end.hour * 60 + end.minute
    return max(0, e - s)


def week_bounds(d: date) -> tuple[date, date]:
    start = d - timedelta(days=d.weekday())
    return start, start + timedelta(days=6)


def month_bounds(d: date) -> tuple[date, date]:
    start = d.replace(day=1)
    nxt = (start.replace(day=28) + timedelta(days=4)).replace(day=1)
    return start, nxt - timedelta(days=1)


def fmt_time(t: time | None) -> str | None:
    return t.strftime("%H:%M") if t else None


def fmt_time_12h(t: time) -> str:
    return t.strftime("%I:%M %p").lstrip("0")

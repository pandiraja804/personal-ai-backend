"""Timezone helpers. All business "now" logic goes through here.

Convention:
- Audit timestamps (created_at/updated_at) are stored as naive UTC DATETIME.
- Plan/activity data is stored as local wall-clock DATE + TIME in the configured
  timezone (Asia/Kolkata), which is how a person reads a schedule.
"""
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from flask import current_app, has_app_context

DEFAULT_TZ = "Asia/Kolkata"

# Tests can override "now" by setting this to a timezone-aware datetime.
_frozen_now: datetime | None = None


def get_tz() -> ZoneInfo:
    name = current_app.config.get("TIMEZONE", DEFAULT_TZ) if has_app_context() else DEFAULT_TZ
    return ZoneInfo(name)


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
    return datetime.now(timezone.utc).replace(tzinfo=None)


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

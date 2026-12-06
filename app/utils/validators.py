"""Request/input validation helpers. Raise ValidationError with a clear message."""
import re
from datetime import date, datetime, time

from flask import request

from .errors import ValidationError

_TIME_FORMATS = ("%H:%M", "%H:%M:%S", "%I:%M %p", "%I:%M%p", "%I %p", "%I%p", "%H.%M", "%I.%M %p", "%I.%M%p")
_DATE_FORMATS = ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y", "%Y/%m/%d", "%d %b %Y", "%d %B %Y", "%b %d %Y", "%B %d %Y")


def get_json_body(required: bool = True) -> dict:
    data = request.get_json(silent=True)
    if data is None:
        if required:
            raise ValidationError("Request body must be valid JSON.")
        return {}
    if not isinstance(data, dict):
        raise ValidationError("Request body must be a JSON object.")
    return data


def require_fields(data: dict, *fields: str) -> None:
    missing = [f for f in fields if data.get(f) in (None, "")]
    if missing:
        raise ValidationError(f"Missing required field(s): {', '.join(missing)}", {"missing": missing})


def parse_date(value, field: str = "date") -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if not isinstance(value, str) or not value.strip():
        raise ValidationError(f"'{field}' must be a date string (YYYY-MM-DD).")
    v = re.sub(r"\s+", " ", value.strip().replace(",", ""))
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(v, fmt).date()
        except ValueError:
            continue
    raise ValidationError(f"Invalid {field} '{value}'. Use YYYY-MM-DD.")


def parse_time(value, field: str = "time") -> time:
    if isinstance(value, datetime):
        return value.time().replace(second=0, microsecond=0)
    if isinstance(value, time):
        return value.replace(second=0, microsecond=0)
    if not isinstance(value, str) or not value.strip():
        raise ValidationError(f"'{field}' must be a time string (HH:MM).")
    v = value.strip().upper().replace("A.M.", "AM").replace("P.M.", "PM")
    v = re.sub(r"\s+", " ", v)
    for fmt in _TIME_FORMATS:
        try:
            return datetime.strptime(v, fmt).time()
        except ValueError:
            continue
    raise ValidationError(f"Invalid {field} '{value}'. Use HH:MM (24-hour).")


def optional_str(data: dict, field: str, max_len: int) -> str | None:
    value = data.get(field)
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValidationError(f"'{field}' must be a string.")
    value = value.strip()
    if len(value) > max_len:
        raise ValidationError(f"'{field}' must be at most {max_len} characters.")
    return value or None


def required_str(data: dict, field: str, max_len: int) -> str:
    value = optional_str(data, field, max_len)
    if not value:
        raise ValidationError(f"'{field}' is required.")
    return value


def parse_int(value, field: str, minimum: int | None = None, maximum: int | None = None) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        raise ValidationError(f"'{field}' must be an integer.")
    if minimum is not None and n < minimum:
        raise ValidationError(f"'{field}' must be >= {minimum}.")
    if maximum is not None and n > maximum:
        raise ValidationError(f"'{field}' must be <= {maximum}.")
    return n


def validate_time_range(start: time, end: time) -> None:
    if end <= start:
        raise ValidationError("end_time must be after start_time.")


def like_pattern(term: str) -> str:
    """Escape LIKE wildcards so user input matches literally (use with .like(..., escape='\\\\'))."""
    escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def pagination_args(default_limit: int = 50, max_limit: int = 200) -> tuple[int, int]:
    limit = parse_int(request.args.get("limit", default_limit), "limit", 1, max_limit)
    offset = parse_int(request.args.get("offset", 0), "offset", 0)
    return limit, offset

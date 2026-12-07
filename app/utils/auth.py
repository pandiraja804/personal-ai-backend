"""Password hashing, signed bearer tokens and login throttling.

- Passwords: Werkzeug scrypt hashes (never stored or logged in clear text).
- Tokens: itsdangerous URL-safe payload {uid, tv} signed with HMAC-SHA256 using SECRET_KEY, with an expiry.
  `tv` must equal users.token_version, so logout / password change revokes every older token.
- Throttling: too many failed logins for one email within a window -> 429 (per process, in memory).
"""
import hashlib
import threading
import time

from flask import current_app
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from werkzeug.security import check_password_hash, generate_password_hash

from .errors import AppError

_SALT = "pai-auth-token-v1"
MIN_PASSWORD_LENGTH = 8
# Compared against when the email is unknown, so response time does not reveal which emails exist.
_DUMMY_HASH = generate_password_hash("not-a-real-password-placeholder")


class AuthError(AppError):
    status = 401
    code = "UNAUTHORIZED"


class TooManyAttemptsError(AppError):
    status = 429
    code = "TOO_MANY_ATTEMPTS"


def hash_password(password: str) -> str:
    return generate_password_hash(password)


def verify_password(password_hash: str | None, password: str) -> bool:
    return check_password_hash(password_hash or _DUMMY_HASH, password) and password_hash is not None


def validate_new_password(password) -> str:
    from .errors import ValidationError

    if not isinstance(password, str) or len(password) < MIN_PASSWORD_LENGTH:
        raise ValidationError(f"Password must be at least {MIN_PASSWORD_LENGTH} characters.")
    if len(password) > 256:
        raise ValidationError("Password is too long.")
    return password


def _serializer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(current_app.config["SECRET_KEY"], salt=_SALT,
                                  signer_kwargs={"digest_method": hashlib.sha256})


def token_ttl_seconds() -> int:
    return int(current_app.config.get("AUTH_TOKEN_TTL_HOURS", 12) * 3600)


def issue_token(user) -> str:
    return _serializer().dumps({"uid": user.id, "tv": user.token_version})


def read_token(token: str) -> dict:
    """Return the verified payload, or raise AuthError (never says *why* beyond expired/invalid)."""
    try:
        payload = _serializer().loads(token, max_age=token_ttl_seconds())
    except SignatureExpired:
        raise AuthError("Your session has expired. Please log in again.")
    except BadSignature:
        raise AuthError("Invalid authentication token.")
    if not isinstance(payload, dict) or not isinstance(payload.get("uid"), int):
        raise AuthError("Invalid authentication token.")
    return payload


# ---------------------------------------------------------------- login throttling

_failures: dict[str, list[float]] = {}
_lock = threading.Lock()


def _window() -> tuple[int, int]:
    cfg = current_app.config
    return int(cfg.get("LOGIN_MAX_ATTEMPTS", 5)), int(cfg.get("LOGIN_LOCKOUT_MINUTES", 15)) * 60


def check_throttle(key: str) -> None:
    limit, window = _window()
    now = time.monotonic()
    with _lock:
        recent = [t for t in _failures.get(key, []) if now - t < window]
        _failures[key] = recent
        if len(recent) >= limit:
            raise TooManyAttemptsError("Too many failed login attempts. Please wait and try again.")


def record_failure(key: str) -> None:
    with _lock:
        _failures.setdefault(key, []).append(time.monotonic())


def clear_failures(key: str) -> None:
    with _lock:
        _failures.pop(key, None)

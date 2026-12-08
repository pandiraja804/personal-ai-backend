"""Password hashing, JWT access tokens, registration input rules and login throttling.

- Passwords: Werkzeug scrypt hashes (never stored or logged in clear text).
- Tokens: JWT (RFC 7519), HS256, signed with JWT_SECRET_KEY (falls back to SECRET_KEY).
  Claims: sub (user id), tv (users.token_version), iat, nbf, exp, iss, typ="access", jti.
  `tv` must equal users.token_version, so logout / password change revokes every older token.
- Throttling: too many failed logins for one login name within a window -> 429 (per process, in memory).
"""
import re
import secrets
import threading
import time

import jwt
from flask import current_app
from werkzeug.security import check_password_hash, generate_password_hash

from .errors import AppError

JWT_ALGORITHM = "HS256"
JWT_ISSUER = "personal-ai-backend"
_LEEWAY_SECONDS = 10  # clock skew tolerated between processes / hosts
MIN_PASSWORD_LENGTH = 8
MAX_PASSWORD_LENGTH = 128
# Login names: lower-case letters, digits, '.', '_' or '-', 3-64 characters, starting with a letter/digit.
# No '@', so a username can never be mistaken for an e-mail address at login.
USERNAME_RE = re.compile(r"[a-z0-9][a-z0-9._-]{2,63}")
EMAIL_RE = re.compile(r"[^@\s]+@[^@\s]+\.[A-Za-z]{2,}")
MAX_EMAIL_LENGTH = 254
MAX_FULL_NAME_LENGTH = 120
# Compared against when the email is unknown, so response time does not reveal which emails exist.
_DUMMY_HASH = generate_password_hash("not-a-real-password-placeholder")


class AuthError(AppError):
    status = 401
    code = "UNAUTHORIZED"


class TooManyAttemptsError(AppError):
    status = 429
    code = "TOO_MANY_ATTEMPTS"


class AccountDisabledError(AppError):
    status = 403
    code = "ACCOUNT_DISABLED"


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


def registration_errors(username, email, password, confirm_password, full_name) -> tuple[dict, dict]:
    """Validate a sign-up form. Returns (clean_values, field_errors); field_errors is empty when valid.

    Values are normalised the way they are stored: username / email lower-case and trimmed.
    """
    errors: dict[str, str] = {}
    username = username.strip().lower() if isinstance(username, str) else ""
    email = email.strip().lower() if isinstance(email, str) else ""
    full_name = " ".join(full_name.split()) if isinstance(full_name, str) else ""
    password = password if isinstance(password, str) else ""
    confirm_password = confirm_password if isinstance(confirm_password, str) else ""

    if not username:
        errors["username"] = "Username is required."
    elif not USERNAME_RE.fullmatch(username):
        errors["username"] = ("Username must be 3-64 characters: letters, numbers, '.', '_' or '-', "
                              "starting with a letter or number.")
    if not email:
        errors["email"] = "Email is required."
    elif len(email) > MAX_EMAIL_LENGTH or not EMAIL_RE.fullmatch(email):
        errors["email"] = "Enter a valid email address."
    if len(full_name) > MAX_FULL_NAME_LENGTH:
        errors["full_name"] = f"Full name must be at most {MAX_FULL_NAME_LENGTH} characters."
    if not password:
        errors["password"] = "Password is required."
    elif len(password) < MIN_PASSWORD_LENGTH:
        errors["password"] = f"Password must be at least {MIN_PASSWORD_LENGTH} characters."
    elif len(password) > MAX_PASSWORD_LENGTH:
        errors["password"] = f"Password must be at most {MAX_PASSWORD_LENGTH} characters."
    elif not (re.search(r"[A-Za-z]", password) and re.search(r"\d", password)):
        errors["password"] = "Password must contain at least one letter and one number."
    elif username and username in password.lower():
        errors["password"] = "Password must not contain your username."
    if not confirm_password:
        errors["confirm_password"] = "Please confirm your password."
    elif password and confirm_password != password:
        errors["confirm_password"] = "Passwords do not match."
    return {"username": username, "email": email, "full_name": full_name or username,
            "password": password}, errors


def _jwt_key() -> str:
    return current_app.config.get("JWT_SECRET_KEY") or current_app.config["SECRET_KEY"]


def token_ttl_seconds() -> int:
    return int(current_app.config.get("AUTH_TOKEN_TTL_HOURS", 12) * 3600)


def issue_token(user) -> str:
    now = int(time.time())
    payload = {"sub": str(user.id), "tv": user.token_version, "typ": "access", "iss": JWT_ISSUER,
               "iat": now, "nbf": now, "exp": now + token_ttl_seconds(), "jti": secrets.token_urlsafe(12)}
    return jwt.encode(payload, _jwt_key(), algorithm=JWT_ALGORITHM)


def read_token(token: str) -> dict:
    """Return {"uid": int, "tv": int}, or raise AuthError (never says *why* beyond expired/invalid)."""
    try:
        payload = jwt.decode(token, _jwt_key(), algorithms=[JWT_ALGORITHM], issuer=JWT_ISSUER,
                             leeway=_LEEWAY_SECONDS, options={"require": ["exp", "iat", "sub", "iss"]})
    except jwt.ExpiredSignatureError:
        raise AuthError("Your session has expired. Please log in again.")
    except jwt.InvalidTokenError:
        raise AuthError("Invalid authentication token.")
    try:
        uid = int(payload["sub"])
    except (TypeError, ValueError):
        raise AuthError("Invalid authentication token.")
    if payload.get("typ") != "access" or not isinstance(payload.get("tv"), int):
        raise AuthError("Invalid authentication token.")
    return {"uid": uid, "tv": payload["tv"]}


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

"""Resolve the acting user.

AUTH_REQUIRED=true (default): the client must send `Authorization: Bearer <token>` obtained from
POST /api/v1/auth/login. The token is the only source of identity; any X-User-Id header is ignored.

AUTH_REQUIRED=false (legacy / test mode): the client sends `X-User-Id` (default 1). If user 1 is
requested and no users exist yet, a default user is created so the single-user setup works.
"""
from flask import current_app, request

from ..extensions import db
from .errors import NotFoundError, ValidationError


def _user_from_token():
    from ..models import User
    from .auth import AuthError, read_token

    header = request.headers.get("Authorization", "")
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise AuthError("Authentication required. Please log in.")
    payload = read_token(token.strip())
    user = db.session.get(User, payload["uid"])
    # Same message for every failure so a token cannot be used to probe accounts.
    if user is None or not user.is_active or user.token_version != payload.get("tv"):
        raise AuthError("Invalid authentication token.")
    return user


def _user_from_header():
    from ..models import User

    raw = request.headers.get("X-User-Id", "1")
    try:
        user_id = int(raw)
    except ValueError:
        raise ValidationError("X-User-Id header must be an integer.")
    user = db.session.get(User, user_id)
    if user is None:
        if user_id == 1 and db.session.query(User.id).first() is None:
            user = User(id=1, name="Default User")
            db.session.add(user)
            db.session.flush()
            if db.engine.dialect.name == "postgresql":
                # An explicit id does not advance the SERIAL sequence; do it so the next User() gets id 2.
                from sqlalchemy import text
                db.session.execute(text("SELECT setval(pg_get_serial_sequence('users', 'id'), "
                                        "(SELECT MAX(id) FROM users))"))
            db.session.commit()
        else:
            raise NotFoundError(f"User {user_id} not found.")
    if not user.is_active:
        raise NotFoundError(f"User {user_id} is inactive.")
    return user


# Cached per *request* (in the WSGI environ), not on flask.g: g belongs to the app context, which can
# outlive a single request (e.g. an outer app context in tests or CLI), and identity must never leak
# from one request to the next.
_CACHE_KEY = "pai.current_user"


def get_current_user():
    """The authenticated User row for this request."""
    cached = request.environ.get(_CACHE_KEY)
    if cached is not None:
        return cached
    user = _user_from_token() if current_app.config.get("AUTH_REQUIRED", True) else _user_from_header()
    request.environ[_CACHE_KEY] = user
    return user


def get_current_user_id() -> int:
    return get_current_user().id

"""Resolve the acting user.

Authentication is out of scope for this phase: the client sends `X-User-Id` (default 1).
If user 1 is requested and no users exist yet, a default user is created so the
single-user setup works out of the box. Replace this with real auth (e.g. JWT) later.
"""
from flask import g, request

from ..extensions import db
from .errors import NotFoundError, ValidationError


def get_current_user_id() -> int:
    if "user_id" in g:
        return g.user_id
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
            db.session.commit()
        else:
            raise NotFoundError(f"User {user_id} not found.")
    if not user.is_active:
        raise NotFoundError(f"User {user_id} is inactive.")
    g.user_id = user.id
    return user.id

"""Default admin login (ADMIN_USERNAME / ADMIN_PASSWORD), created idempotently.

One implementation, used by the `flask auth init-admin` command and, so that a Render deploy does not
depend on its dashboard Start Command, by the web server once at start-up (app/__init__.py).

Rules:
  - a user with that username and a password already exists -> nothing changes (never overwritten);
  - that user exists without a password -> the password is set (there was nothing to overwrite);
  - no account can log in yet -> the login is attached to the oldest active user without one
    (user 1 in a single-user install), so the admin sees the existing schedules, chats and memories;
  - otherwise a new user is created.
The password comes from ADMIN_PASSWORD. Only development (FLASK_ENV=development, a database on this
machine, not on Render) falls back to DEFAULT_ADMIN_PASSWORD. It is stored only as a Werkzeug hash and
never logged or printed.
"""
import os
import re

from flask import current_app
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

USERNAME_RE = r"[a-z0-9][a-z0-9._-]{1,63}"


def ensure_admin() -> tuple[str, str]:
    """Create or complete the admin login. Returns (status, message); status is one of
    'created', 'assigned', 'password-set', 'exists' or 'skipped'. Needs an app context."""
    from ..extensions import db
    from ..models import User
    from ..utils.auth import hash_password, validate_new_password
    from ..utils.errors import ValidationError

    cfg = current_app.config
    username = (cfg.get("ADMIN_USERNAME") or "admin").strip().lower()
    if not re.fullmatch(USERNAME_RE, username):
        return "skipped", "ADMIN_USERNAME must be 2-64 characters: a-z, 0-9, '.', '_' or '-'."

    existing = db.session.scalar(select(User).where(func.lower(User.username) == username))
    if existing is not None and existing.password_hash is not None:
        if existing.role != "admin":  # the admin login always has the admin role (not a credential)
            existing.role = "admin"
            db.session.commit()
        return "exists", f"user '{username}' already exists (id {existing.id}); credentials unchanged."

    on_render = bool(os.getenv("RENDER"))
    # The development default may only ever reach a database on this machine: never Render's, even
    # when DATABASE_URL points there from a local shell.
    local_db = (db.engine.url.host or "localhost") in ("localhost", "127.0.0.1", "::1")
    password, source = cfg.get("ADMIN_PASSWORD"), "ADMIN_PASSWORD"
    if not password and cfg.get("DEFAULT_ADMIN_PASSWORD") and not on_render and local_db:
        password, source = cfg["DEFAULT_ADMIN_PASSWORD"], "the development default"
    if not password:
        return "skipped", ("ADMIN_PASSWORD is not set, so no admin login was created "
                           "(Render: add it under Environment, at least 8 characters).")
    if source == "ADMIN_PASSWORD" and (on_render or not local_db or not cfg.get("DEBUG")):
        try:
            validate_new_password(password)  # production: same policy as change-password (>= 8 chars)
        except ValidationError as exc:
            return "skipped", f"ADMIN_PASSWORD rejected: {exc.message}"

    if existing is not None:
        existing.password_hash = hash_password(password)
        target, status, action = existing, "password-set", "password set on existing user"
    else:
        target = None
        if db.session.scalar(select(User.id).where(User.password_hash.is_not(None)).limit(1)) is None:
            target = db.session.scalar(
                select(User).where(User.username.is_(None), User.password_hash.is_(None), User.is_active.is_(True))
                .order_by(User.id).limit(1)
            )
        if target is not None:
            target.username = username
            target.password_hash = hash_password(password)
            status, action = "assigned", f"assigned to existing user {target.id} ({target.name})"
        else:
            target = User(name=cfg.get("ADMIN_NAME") or "Admin", username=username,
                          password_hash=hash_password(password))
            db.session.add(target)
            status, action = "created", "created as a new user"
    target.role = "admin"
    try:
        db.session.commit()
    except IntegrityError:  # another process created it at the same moment
        db.session.rollback()
        return "exists", f"user '{username}' already exists; credentials unchanged."
    return status, f"login '{username}' {action} (id {target.id}), password from {source}."

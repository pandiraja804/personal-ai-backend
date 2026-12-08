"""Account registration and credential checks (used by app/routes/auth_routes.py).

Both functions run in one database transaction each: they either commit everything or roll back.
Passwords are hashed before they reach the database and are never logged or returned.
"""
import logging

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError

from ..extensions import db
from ..models import User
from ..utils.auth import (AccountDisabledError, AuthError, check_throttle, clear_failures, hash_password,
                          record_failure, registration_errors, verify_password)
from ..utils.datetime_utils import utcnow_naive
from ..utils.errors import AppError, ConflictError, ValidationError, describe_db_error

log = logging.getLogger(__name__)

USERNAME_TAKEN = "This username is already taken."
EMAIL_TAKEN = "An account with this email already exists."


def _taken(username: str, email: str) -> dict:
    rows = db.session.execute(
        select(func.lower(User.username), func.lower(User.email))
        .where(or_(func.lower(User.username).in_([username, email]), func.lower(User.email).in_([username, email])))
    ).all()
    errors = {}
    for row_username, row_email in rows:
        # A username may not equal someone's e-mail either: one login field accepts both.
        if username in (row_username, row_email):
            errors["username"] = USERNAME_TAKEN
        if email in (row_username, row_email):
            errors["email"] = EMAIL_TAKEN
    return errors


def register_user(data: dict) -> User:
    """Create a login account (role 'user', active, unverified). Raises ValidationError (422) for bad
    input and ConflictError (409) when the username or e-mail is already registered."""
    clean, errors = registration_errors(data.get("username"), data.get("email"), data.get("password"),
                                        data.get("confirm_password"), data.get("full_name"))
    if errors:
        raise ValidationError(next(iter(errors.values())), {"fields": errors})
    conflicts = _taken(clean["username"], clean["email"])
    if conflicts:
        raise ConflictError(next(iter(conflicts.values())), {"fields": conflicts})

    user = User(name=clean["full_name"], username=clean["username"], email=clean["email"],
                password_hash=hash_password(clean["password"]), role="user", is_active=True, is_verified=False)
    db.session.add(user)
    try:
        db.session.commit()
    except IntegrityError as exc:
        db.session.rollback()
        # Two sign-ups for the same name at the same moment: the unique indexes decide, we report it.
        conflicts = _taken(clean["username"], clean["email"])
        if conflicts:
            raise ConflictError(next(iter(conflicts.values())), {"fields": conflicts})
        # Anything else (e.g. an id sequence behind the existing rows) is a server problem, not a
        # duplicate: log it without the password and let the user retry.
        log.error("Registration insert failed: %s", describe_db_error(exc))
        raise AppError("We could not create your account right now. Please try again.", status=500,
                       code="REGISTRATION_FAILED")
    return user


def authenticate(identifier: str, password: str) -> User:
    """Check a username-or-email + password. Records last_login_at on success.

    Unknown user and wrong password give the same 401 (and take the same time). A disabled account is
    reported as such (403) only after the correct password was given, so it reveals nothing new.
    """
    identifier = identifier.strip().lower()
    throttle_key = f"login:{identifier}"
    check_throttle(throttle_key)
    user = db.session.scalar(
        select(User).where(or_(func.lower(User.username) == identifier, func.lower(User.email) == identifier))
        .order_by(User.id).limit(1)
    )
    # verify_password always runs a hash comparison, so unknown users take as long as wrong passwords.
    if not verify_password(user.password_hash if user else None, password):
        record_failure(throttle_key)
        raise AuthError("Invalid username or password.")
    if not user.is_active:
        raise AccountDisabledError("This account has been deactivated. Please contact the administrator.")
    clear_failures(throttle_key)
    user.last_login_at = utcnow_naive()
    db.session.commit()
    return user

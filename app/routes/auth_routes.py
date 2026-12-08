"""Account and session endpoints. Everything else under /api/v1 requires the token returned by login
(when AUTH_REQUIRED is on).

Public:         POST /auth/register, POST /auth/login
Authenticated:  GET /auth/me, POST /auth/logout, POST /auth/change-password
"""
from flask import Blueprint, current_app

from ..extensions import db
from ..utils.auth import AuthError, hash_password, issue_token, token_ttl_seconds, validate_new_password, verify_password
from ..utils.current_user import get_current_user
from ..utils.errors import AppError
from ..utils.response import success
from ..utils.validators import get_json_body, require_fields

bp = Blueprint("auth", __name__)


def _session_payload(user) -> dict:
    token = issue_token(user)
    # "token" is the original field name (kept for existing clients); "access_token" is the standard one.
    return {"access_token": token, "token": token, "token_type": "Bearer", "expires_in": token_ttl_seconds(),
            "user": user.to_dict()}


@bp.post("/auth/register")
def register():
    """Body: {"username", "email", "full_name", "password", "confirm_password"} -> 201 {"user": {...}}.

    Does not sign the user in: the client shows the login page next.
    """
    from ..services.auth_service import register_user

    if not current_app.config.get("REGISTRATION_ENABLED", True):
        raise AppError("Sign-up is disabled on this server.", status=403, code="REGISTRATION_DISABLED")
    if not current_app.config.get("AUTH_REQUIRED", True):
        # Without token auth every request may claim any user via X-User-Id: separate accounts would not
        # actually be private, so refuse to create them.
        raise AppError("Sign-up needs AUTH_REQUIRED=true on the server.", status=403, code="REGISTRATION_DISABLED")
    user = register_user(get_json_body())
    return success({"user": user.to_dict()}, status=201, message="Account created successfully")


@bp.post("/auth/login")
def login():
    """Body: {"username": "...", "password": "..."} or the original {"email": "...", "password": "..."}.

    The login name matches a user's username or email (case-insensitive), so either field works.
    """
    from ..services.auth_service import authenticate

    data = get_json_body()
    has_email_only = data.get("username") in (None, "") and data.get("email") not in (None, "")
    identifier_field = "email" if has_email_only else "username"
    require_fields(data, identifier_field, "password")
    password = data["password"] if isinstance(data["password"], str) else ""
    user = authenticate(str(data[identifier_field]), password)
    return success(_session_payload(user), message="Login successful")


@bp.get("/auth/me")
def me():
    return success(get_current_user().to_dict())


@bp.post("/auth/logout")
def logout():
    """Revoke every token of this user (all devices)."""
    user = get_current_user()
    user.token_version += 1
    db.session.commit()
    return success({"logged_out": True}, message="Logged out")


@bp.post("/auth/change-password")
def change_password():
    user = get_current_user()
    data = get_json_body()
    require_fields(data, "current_password", "new_password")
    if not verify_password(user.password_hash, str(data["current_password"])):
        raise AuthError("Current password is incorrect.")
    user.password_hash = hash_password(validate_new_password(data["new_password"]))
    user.token_version += 1  # other sessions are signed out; this response carries a fresh token
    db.session.commit()
    return success(_session_payload(user))

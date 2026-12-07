"""Login / session endpoints. Everything else under /api/v1 requires the token returned here
(when AUTH_REQUIRED is on)."""
from flask import Blueprint

from ..extensions import db
from ..utils.auth import (AuthError, check_throttle, clear_failures, hash_password, issue_token, record_failure,
                          token_ttl_seconds, validate_new_password, verify_password)
from ..utils.current_user import get_current_user
from ..utils.response import success
from ..utils.validators import get_json_body, require_fields

bp = Blueprint("auth", __name__)


def _session_payload(user) -> dict:
    return {"token": issue_token(user), "token_type": "Bearer", "expires_in": token_ttl_seconds(),
            "user": user.to_dict()}


@bp.post("/auth/login")
def login():
    from sqlalchemy import func, select

    from ..models import User

    data = get_json_body()
    require_fields(data, "email", "password")
    email = str(data["email"]).strip().lower()
    password = data["password"] if isinstance(data["password"], str) else ""
    throttle_key = f"login:{email}"
    check_throttle(throttle_key)
    user = db.session.scalar(select(User).where(func.lower(User.email) == email))
    # verify_password always runs a hash comparison, so unknown emails take as long as wrong passwords.
    if not verify_password(user.password_hash if user else None, password) or not user.is_active:
        record_failure(throttle_key)
        raise AuthError("Invalid email or password.")
    clear_failures(throttle_key)
    return success(_session_payload(user))


@bp.get("/auth/me")
def me():
    return success(get_current_user().to_dict())


@bp.post("/auth/logout")
def logout():
    """Revoke every token of this user (all devices)."""
    user = get_current_user()
    user.token_version += 1
    db.session.commit()
    return success({"logged_out": True})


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

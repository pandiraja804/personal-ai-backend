from flask import Blueprint, current_app
from sqlalchemy import text

from ..extensions import db
from ..utils.datetime_utils import now_local
from ..utils.errors import describe_db_error
from ..utils.response import error, success

bp = Blueprint("health", __name__)


@bp.get("/health")
def health():
    db_ok, db_error = True, None
    try:
        db.session.execute(text("SELECT 1"))
    except Exception as exc:  # report, don't crash
        db_ok, db_error = False, exc.__class__.__name__
        db.session.rollback()
        current_app.logger.error("Health check: database unavailable: %s", describe_db_error(exc))
    from .. import code_fingerprint
    from ..services.document_service import PARSER_VERSION

    restart_required = code_fingerprint(current_app.root_path) > current_app.config.get("CODE_FINGERPRINT_AT_START", 0)
    payload = {
        "status": "ok" if db_ok else "degraded",
        "parser_version": PARSER_VERSION,
        "restart_required": restart_required,
        "database": "connected" if db_ok else f"unavailable ({db_error})",
        "openai_configured": bool(current_app.config.get("OPENAI_API_KEY")),
        "timezone": current_app.config["TIMEZONE"],
        "server_time_local": now_local().isoformat(timespec="seconds"),
    }
    if not db_ok:
        return error("Database unavailable", 503, "DB_UNAVAILABLE", payload)
    return success(payload)

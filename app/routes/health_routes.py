from flask import Blueprint, current_app
from sqlalchemy import text

from ..extensions import db
from ..utils.datetime_utils import now_local
from ..utils.errors import describe_db_error, is_missing_table
from ..utils.response import error, success

bp = Blueprint("health", __name__)


@bp.get("/health")
def health():
    db_ok, db_error, schema_revision = True, None, None
    try:
        db.session.execute(text("SELECT 1"))
        # A reachable but never-migrated database must not report healthy: every API would fail.
        schema_revision = db.session.execute(text("SELECT version_num FROM alembic_version")).scalar()
    except Exception as exc:  # report, don't crash
        db_ok = False
        db_error = "schema missing" if is_missing_table(exc) else exc.__class__.__name__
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
        "schema_revision": schema_revision,
        "openai_configured": bool(current_app.config.get("OPENAI_API_KEY")),
        "timezone": current_app.config["TIMEZONE"],
        "server_time_local": now_local().isoformat(timespec="seconds"),
    }
    if not db_ok:
        code = "DB_SCHEMA_MISSING" if db_error == "schema missing" else "DB_UNAVAILABLE"
        return error("Database unavailable", 503, code, payload)
    return success(payload)

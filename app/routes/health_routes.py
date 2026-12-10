from flask import Blueprint, current_app
from sqlalchemy import text

from ..extensions import db
from ..utils.datetime_utils import now_local
from ..utils.errors import describe_db_error, is_missing_table
from ..utils.response import error, success

bp = Blueprint("health", __name__)

_schema_head: str | None = None


def _expected_schema_head() -> str | None:
    """Latest Alembic revision shipped with this code (read once from migrations/; None if unreadable)."""
    global _schema_head
    if _schema_head is None:
        try:
            import os

            from alembic.script import ScriptDirectory

            directory = os.path.join(os.path.dirname(current_app.root_path), "migrations")
            _schema_head = ScriptDirectory(directory).get_current_head()
        except Exception:  # informational only, never break the health check
            current_app.logger.warning("Health check: could not read Alembic head revision", exc_info=True)
    return _schema_head


def _ai_status() -> dict:
    try:
        from ..services import ai_service
        return ai_service.get_ai().describe()
    except Exception:  # informational only, never break the health check
        current_app.logger.warning("Health check: AI provider status unavailable", exc_info=True)
        return {"provider": None, "configured": False, "available": False, "state": "error"}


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

    schema_head = _expected_schema_head()
    if db_ok and schema_head and schema_revision != schema_head:
        current_app.logger.error("Health check: database schema %s is behind code %s; run `flask db upgrade`.",
                                 schema_revision, schema_head)
    restart_required = code_fingerprint(current_app.root_path) > current_app.config.get("CODE_FINGERPRINT_AT_START", 0)
    payload = {
        "status": "ok" if db_ok else "degraded",
        "parser_version": PARSER_VERSION,
        "restart_required": restart_required,
        "database": "connected" if db_ok else f"unavailable ({db_error})",
        "schema_revision": schema_revision,
        # False means `flask db upgrade` has not been run against this database: endpoints that use
        # the newer columns (e.g. login -> users.password_hash) will fail until it is.
        "schema_head": schema_head,
        "schema_up_to_date": (schema_revision == schema_head) if (db_ok and schema_head) else None,
        # Active AI provider and its state (never the key). openai_configured is kept for older clients.
        "ai": _ai_status(),
        "openai_configured": bool(current_app.config.get("OPENAI_API_KEY")),
        "timezone": current_app.config["TIMEZONE"],
        "server_time_local": now_local().isoformat(timespec="seconds"),
    }
    if not db_ok:
        code = "DB_SCHEMA_MISSING" if db_error == "schema missing" else "DB_UNAVAILABLE"
        return error("Database unavailable", 503, code, payload)
    return success(payload)

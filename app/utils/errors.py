"""Application exceptions and centralised error handlers."""
import logging
import re

from flask import Flask
from werkzeug.exceptions import HTTPException

from .response import error

log = logging.getLogger(__name__)

_URL_PASSWORD = re.compile(r"(://[^:/@\s]+:)[^@\s]+@")
_PASSWORD_KV = re.compile(r"(password\s*=\s*)\S+", re.IGNORECASE)


def describe_db_error(exc: Exception) -> str:
    """One-line, credential-free description of a database error for server logs.

    Includes the driver's own message (e.g. 'connection refused', 'password authentication failed',
    'relation "users" does not exist') and the target host/database, never the password or the
    bound query parameters.
    """
    orig = getattr(exc, "orig", None) or exc
    detail = " ".join(str(orig).split())[:500]
    detail = _PASSWORD_KV.sub(r"\1***", _URL_PASSWORD.sub(r"\1***@", detail))
    target = ""
    try:
        from ..extensions import db

        url = db.engine.url
        target = f" [{url.drivername} host={url.host or '-'} db={url.database or '-'}]"
    except Exception:  # pragma: no cover - outside an app context
        pass
    return f"{exc.__class__.__name__}/{orig.__class__.__name__}{target}: {detail}"


def is_missing_table(exc: Exception) -> bool:
    """True when the driver says a table does not exist (PostgreSQL 42P01, MySQL 1146)."""
    orig = getattr(exc, "orig", None)
    if getattr(orig, "pgcode", None) == "42P01":
        return True
    args = getattr(orig, "args", None) or ()
    return bool(args) and args[0] == 1146


def is_missing_column(exc: Exception) -> bool:
    """True when the driver says a column does not exist (PostgreSQL 42703, MySQL 1054).

    This happens when the code is newer than the database schema, i.e. a migration was not applied
    (e.g. users.password_hash before `flask db upgrade` ran the authentication migration).
    """
    orig = getattr(exc, "orig", None)
    if getattr(orig, "pgcode", None) == "42703":
        return True
    args = getattr(orig, "args", None) or ()
    return bool(args) and args[0] == 1054


class AppError(Exception):
    status = 400
    code = "BAD_REQUEST"

    def __init__(self, message: str, details=None, status: int | None = None, code: str | None = None):
        super().__init__(message)
        self.message = message
        self.details = details
        if status:
            self.status = status
        if code:
            self.code = code


class ValidationError(AppError):
    status = 422
    code = "VALIDATION_ERROR"


class NotFoundError(AppError):
    status = 404
    code = "NOT_FOUND"


class ConflictError(AppError):
    status = 409
    code = "CONFLICT"


class AIServiceError(AppError):
    status = 503
    code = "AI_SERVICE_ERROR"


def register_error_handlers(app: Flask) -> None:
    @app.errorhandler(AppError)
    def _app_error(exc: AppError):
        return error(exc.message, exc.status, exc.code, exc.details)

    @app.errorhandler(HTTPException)
    def _http_error(exc: HTTPException):
        code = (exc.name or "HTTP_ERROR").upper().replace(" ", "_")
        return error(exc.description or exc.name, exc.code or 500, code)

    from sqlalchemy.exc import IntegrityError, InterfaceError, OperationalError, ProgrammingError

    @app.errorhandler(IntegrityError)
    def _integrity_error(exc):
        # A unique/foreign-key/check constraint rejected the write (e.g. a duplicate entry or a
        # concurrent double submit). This is a client-visible conflict, not a server crash.
        from ..extensions import db

        try:
            db.session.rollback()
        except Exception:  # pragma: no cover
            pass
        log.warning("Integrity conflict: %s", describe_db_error(exc))
        return error("This change conflicts with an existing record.", 409, "CONFLICT")

    @app.errorhandler(ProgrammingError)
    def _programming_error(exc):
        from ..extensions import db

        try:
            db.session.rollback()
        except Exception:  # pragma: no cover
            pass
        if is_missing_table(exc):
            log.error("Database schema missing (run `flask db upgrade`): %s", describe_db_error(exc))
            return error("The database schema is not set up yet. Please try again later.", 503,
                         "DB_SCHEMA_MISSING")
        if is_missing_column(exc):
            log.error("Database schema is out of date (run `flask db upgrade`): %s", describe_db_error(exc))
            return error("The database schema is not up to date. Please try again later.", 503,
                         "DB_SCHEMA_MISSING")
        log.error("Database programming error: %s", describe_db_error(exc))
        return error("An unexpected error occurred.", 500, "INTERNAL_ERROR")

    @app.errorhandler(OperationalError)
    @app.errorhandler(InterfaceError)
    def _db_unavailable(exc):
        from ..extensions import db

        try:
            db.session.rollback()
        except Exception:  # pragma: no cover
            pass
        log.error("Database unavailable: %s", describe_db_error(exc))
        return error("The database is unavailable right now. Please try again shortly.", 503,
                     "DB_UNAVAILABLE")

    @app.errorhandler(Exception)
    def _unhandled(exc: Exception):
        from ..extensions import db

        try:
            db.session.rollback()
        except Exception:  # pragma: no cover
            pass
        log.exception("Unhandled error")
        return error("An unexpected error occurred.", 500, "INTERNAL_ERROR")

"""Application exceptions and centralised error handlers."""
import logging

from flask import Flask
from werkzeug.exceptions import HTTPException

from .response import error

log = logging.getLogger(__name__)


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

    from sqlalchemy.exc import InterfaceError, OperationalError

    @app.errorhandler(OperationalError)
    @app.errorhandler(InterfaceError)
    def _db_unavailable(exc):
        from ..extensions import db

        try:
            db.session.rollback()
        except Exception:  # pragma: no cover
            pass
        log.error("Database unavailable: %s", exc.__class__.__name__)
        return error("The database is unavailable right now. Please check that MySQL is running.", 503,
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

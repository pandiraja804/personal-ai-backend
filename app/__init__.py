
"""Flask application factory for the Personal AI Assistant backend."""

import logging
import os

from flask import Flask

from .config import get_config
from .extensions import cors, db, migrate
from .utils.errors import register_error_handlers


def _configure_logging(level: str) -> None:
    logging.basicConfig(
        level=getattr(logging, (level or "INFO").upper(), logging.INFO),
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    )

    for noisy in ("httpx", "httpcore", "openai"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def code_fingerprint(package_dir: str) -> float:
    """Newest modification time of the backend's Python sources."""
    newest = 0.0

    for root, _dirs, files in os.walk(package_dir):
        for f in files:
            if f.endswith(".py"):
                newest = max(
                    newest,
                    os.path.getmtime(os.path.join(root, f))
                )

    return newest


def _is_web_server_process() -> bool:
    """True under gunicorn / `flask run` (the reloader's child), False for other `flask ...` commands
    such as `flask db upgrade`, which may run before the schema exists."""
    import sys

    if os.path.basename(sys.argv[0]).lower().startswith("flask") and "run" not in sys.argv[1:]:
        return False
    if os.environ.get("FLASK_RELOAD", "false").lower() == "true" and os.environ.get("WERKZEUG_RUN_MAIN") != "true":
        return False
    return True


def _bootstrap_admin(app: Flask) -> None:
    from .services.admin_bootstrap import ensure_admin

    log = logging.getLogger(__name__)
    if not _is_web_server_process():
        return
    with app.app_context():
        try:
            status, message = ensure_admin()
        except Exception as exc:  # e.g. database not reachable or not migrated yet
            from .extensions import db
            from .utils.errors import describe_db_error

            db.session.rollback()
            log.error("Admin login setup failed: %s", describe_db_error(exc))
            return
        finally:
            from .extensions import db

            db.session.remove()
    (log.warning if status == "skipped" else log.info)("Admin login %s: %s", status, message)


def create_app(config_name: str | None = None) -> Flask:
    app = Flask(__name__)

    app.config.from_object(get_config(config_name))

    app.config["CODE_FINGERPRINT_AT_START"] = code_fingerprint(
        app.root_path
    )

    _configure_logging(app.config.get("LOG_LEVEL"))

    if not app.config.get("SECRET_KEY"):
        raise RuntimeError(
            "SECRET_KEY is not set. Add it to your .env file."
        )

    startup_log = logging.getLogger(__name__)

    if (
        app.config.get("AUTH_REQUIRED")
        and len(app.config["SECRET_KEY"]) < 32
        and not app.config.get("TESTING")
    ):
        startup_log.warning(
            "SECRET_KEY is shorter than 32 characters; "
            "use a long random value in production."
        )

    if app.config.get("DEBUG") and os.getenv("RENDER"):
        startup_log.warning(
            "DEBUG is on in a Render deployment; "
            "set FLASK_ENV=production."
        )

    os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)

    # Database configuration
    from sqlalchemy.engine import make_url

    db_url = make_url(app.config["SQLALCHEMY_DATABASE_URI"])

    logging.getLogger(__name__).info(
        "Database: %s host=%s db=%s",
        db_url.drivername,
        db_url.host or "-",
        db_url.database or "-"
    )

    # Initialize database and migrations
    db.init_app(app)

    migrate.init_app(
        app,
        db,
        directory=os.path.join(
            os.path.dirname(app.root_path),
            "migrations"
        )
    )

    # --------------------------------------------------
    # CORS CONFIGURATION
    # --------------------------------------------------

    cors_origins = app.config.get("CORS_ORIGINS", [])

    if isinstance(cors_origins, str):
        cors_origins = [
            origin.strip()
            for origin in cors_origins.split(",")
            if origin.strip()
        ]

    cors.init_app(
        app,
        resources={
            r"/api/*": {
                "origins": cors_origins
            }
        },
        supports_credentials=True,
        # Exact request headers the Angular client sends (no wildcard). X-User-Id is sent by every
        # request; without it here the browser's preflight fails and every call looks "offline".
        # With AUTH_REQUIRED=true the backend ignores X-User-Id and uses only the Bearer token.
        allow_headers=[
            "Content-Type",
            "Authorization",
            "X-User-Id"
        ],
        methods=[
            "GET",
            "POST",
            "PUT",
            "PATCH",
            "DELETE",
            "OPTIONS"
        ]
    )

    logging.getLogger(__name__).info(
        "CORS configured for origins: %s",
        cors_origins
    )

    # Register models
    from . import models  # noqa: F401

    # Register services
    from .services import (
        assistant_service,
        chat_integrations,
        memory_service,
        personal_assistant_service,
        productivity_service,
    )

    # Register routes and error handlers
    from .routes import register_blueprints

    register_blueprints(app)
    register_error_handlers(app)

    # Register CLI commands
    from .commands import register_commands

    register_commands(app)

    # Default admin login (same code as `flask auth init-admin`): runs once when the web server starts,
    # so a deploy works even if the host's start command does not call init-admin. Idempotent; never
    # overwrites a password; never stops start-up.
    if not app.config.get("TESTING"):
        _bootstrap_admin(app)

    # Start scheduler
    if (
        app.config.get("SCHEDULER_ENABLED")
        and not app.config.get("TESTING")
    ):
        from .services.scheduler_service import start_scheduler

        start_scheduler(app)

    return app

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
    # Keep third-party HTTP client logs quiet so request headers (API keys) never leak.
    for noisy in ("httpx", "httpcore", "openai"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def code_fingerprint(package_dir: str) -> float:
    """Newest modification time of the backend's Python sources."""
    newest = 0.0
    for root, _dirs, files in os.walk(package_dir):
        for f in files:
            if f.endswith(".py"):
                newest = max(newest, os.path.getmtime(os.path.join(root, f)))
    return newest


def create_app(config_name: str | None = None) -> Flask:
    app = Flask(__name__)
    app.config.from_object(get_config(config_name))
    # Lets /health detect a server that is still running code older than the files on disk.
    app.config["CODE_FINGERPRINT_AT_START"] = code_fingerprint(app.root_path)
    _configure_logging(app.config.get("LOG_LEVEL"))

    if not app.config.get("SECRET_KEY"):
        raise RuntimeError("SECRET_KEY is not set. Add it to your .env file.")
    startup_log = logging.getLogger(__name__)
    if app.config.get("AUTH_REQUIRED") and len(app.config["SECRET_KEY"]) < 32 and not app.config.get("TESTING"):
        # Login tokens are signed with SECRET_KEY: a short key makes them guessable.
        startup_log.warning("SECRET_KEY is shorter than 32 characters; use a long random value in production.")
    if app.config.get("DEBUG") and os.getenv("RENDER"):
        startup_log.warning("DEBUG is on in a Render deployment; set FLASK_ENV=production.")

    os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)

    # Which database this process uses (never the password): confirms e.g. that Render's DATABASE_URL
    # was picked up rather than the local MySQL fallback.
    from sqlalchemy.engine import make_url

    db_url = make_url(app.config["SQLALCHEMY_DATABASE_URI"])
    logging.getLogger(__name__).info("Database: %s host=%s db=%s", db_url.drivername, db_url.host or "-",
                                     db_url.database or "-")

    db.init_app(app)
    migrate.init_app(app, db, directory=os.path.join(os.path.dirname(app.root_path), "migrations"))
    cors.init_app(app, resources={r"/api/*": {"origins": app.config["CORS_ORIGINS"]}})

    from . import models  # noqa: F401  (register models with SQLAlchemy metadata)
    # Register chatbot intent handlers and context providers for all six modules.
    from .services import (assistant_service, chat_integrations, memory_service,  # noqa: F401
                           personal_assistant_service, productivity_service)
    from .routes import register_blueprints

    register_blueprints(app)
    register_error_handlers(app)

    from .commands import register_commands

    register_commands(app)

    if app.config.get("SCHEDULER_ENABLED") and not app.config.get("TESTING"):
        from .services.scheduler_service import start_scheduler

        start_scheduler(app)

    return app

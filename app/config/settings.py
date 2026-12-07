"""Application configuration loaded from environment variables (.env via python-dotenv).

No credentials are hardcoded here. Every secret comes from the environment.
"""
import os
from pathlib import Path
from urllib.parse import quote_plus

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parents[2]
load_dotenv(BASE_DIR / ".env")


_PLACEHOLDERS = {"sk-your-key-here", "your_mysql_user", "your_mysql_password", "change-me-to-a-long-random-string"}


def _env(name: str, default: str | None = None) -> str | None:
    value = os.getenv(name)
    if value in (None, "") or value in _PLACEHOLDERS:
        return default
    return value



def _normalize_postgres_url(url: str) -> str:
    """postgres:// (Heroku/Render style) -> postgresql+psycopg2:// ; other URLs are returned unchanged."""
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    if url.startswith("postgresql://"):
        url = "postgresql+psycopg2://" + url[len("postgresql://"):]
    return url


def build_database_uri(database_name: str | None = None) -> str:

    # PostgreSQL (local or Render) when DATABASE_URL is configured
    if database_name is None:
        database_url = _env("DATABASE_URL")
        if database_url:
            return _normalize_postgres_url(database_url)

    # Local: Retain existing MySQL configuration
    user = quote_plus(_env("DATABASE_USER", "") or "")
    password = quote_plus(_env("DATABASE_PASSWORD", "") or "")
    host = _env("DATABASE_HOST", "localhost")
    port = _env("DATABASE_PORT", "3306")

    name = database_name or _env(
        "DATABASE_NAME",
        "personal_ai_assistant"
    )

    auth = f"{user}:{password}@" if password else f"{user}@"

    return (
        f"mysql+pymysql://{auth}{host}:{port}/{name}"
        "?charset=utf8mb4"
    )




class BaseConfig:
    SECRET_KEY = _env("SECRET_KEY")
    TIMEZONE = _env("TIMEZONE", "Asia/Kolkata")

    SQLALCHEMY_DATABASE_URI = build_database_uri()
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    # hide_parameters: SQL error messages in logs never include bound values (chat text, memories...).
    SQLALCHEMY_ENGINE_OPTIONS = {"pool_pre_ping": True, "pool_recycle": 280, "hide_parameters": True}

    # Authentication: when true, every API call (except /health and /auth/login) needs a Bearer token
    # and X-User-Id is ignored. Set AUTH_REQUIRED=false only for local tooling that predates login.
    AUTH_REQUIRED = (_env("AUTH_REQUIRED", "true") or "true").lower() == "true"
    AUTH_TOKEN_TTL_HOURS = float(_env("AUTH_TOKEN_TTL_HOURS", "12"))
    LOGIN_MAX_ATTEMPTS = int(_env("LOGIN_MAX_ATTEMPTS", "5"))
    LOGIN_LOCKOUT_MINUTES = int(_env("LOGIN_LOCKOUT_MINUTES", "15"))

    OPENAI_API_KEY = _env("OPENAI_API_KEY")
    OPENAI_MODEL = _env("OPENAI_MODEL", "gpt-4o-mini")
    # Kept well under the gunicorn worker timeout (120 s): a chat turn can make two AI calls.
    OPENAI_TIMEOUT_SECONDS = float(_env("OPENAI_TIMEOUT_SECONDS", "20"))

    UPLOAD_FOLDER = str((BASE_DIR / (_env("UPLOAD_FOLDER", "uploads") or "uploads")).resolve())
    MAX_CONTENT_LENGTH = int(_env("MAX_UPLOAD_MB", "10")) * 1024 * 1024
    ALLOWED_UPLOAD_EXTENSIONS = {"pdf", "xlsx", "csv", "docx"}

    # Tracking window (local time, TIMEZONE)
    TRACKING_START_HOUR = int(_env("TRACKING_START_HOUR", "9"))
    TRACKING_END_HOUR = int(_env("TRACKING_END_HOUR", "21"))

    SCHEDULER_ENABLED = (_env("SCHEDULER_ENABLED", "true") or "true").lower() == "true"
    # Comma-separated exact origins (no wildcard), e.g. "http://localhost:4200,https://app.example.com".
    # Whitespace and trailing slashes are ignored so a hand-typed Render env value still matches.
    CORS_ORIGINS = [o.strip().rstrip("/") for o in (_env("CORS_ORIGINS", "http://localhost:4200") or "").split(",")
                    if o.strip()]
    LOG_LEVEL = _env("LOG_LEVEL", "INFO")
    JSON_SORT_KEYS = False


class DevelopmentConfig(BaseConfig):
    DEBUG = True


class ProductionConfig(BaseConfig):
    DEBUG = False


def _test_database_uri() -> str:
    """TEST_DATABASE_URL (e.g. local PostgreSQL) if set, else the MySQL settings with TEST_DATABASE_NAME.
    DATABASE_URL is never used for tests (it may point at production); conftest also refuses any
    database whose name does not end in _test."""
    url = _env("TEST_DATABASE_URL")
    if url:
        return _normalize_postgres_url(url)
    return build_database_uri(_env("TEST_DATABASE_NAME", "personal_ai_assistant_test"))


class TestingConfig(BaseConfig):
    TESTING = True
    SCHEDULER_ENABLED = False
    SQLALCHEMY_DATABASE_URI = _test_database_uri()
    SECRET_KEY = "test-secret-key"
    OPENAI_API_KEY = "test-key-not-used"
    # Pinned so test results never depend on the developer's .env values.
    TIMEZONE = "Asia/Kolkata"
    TRACKING_START_HOUR = 9
    TRACKING_END_HOUR = 21
    CORS_ORIGINS = ["http://localhost:4200"]
    # Most tests exercise endpoints via X-User-Id; the auth tests switch this on explicitly.
    AUTH_REQUIRED = False


CONFIG_BY_NAME = {
    "development": DevelopmentConfig,
    "production": ProductionConfig,
    "testing": TestingConfig,
}


def get_config(name: str | None = None):
    name = name or _env("FLASK_ENV", "development")
    return CONFIG_BY_NAME.get(name, DevelopmentConfig)

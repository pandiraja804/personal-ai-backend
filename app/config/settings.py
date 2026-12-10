
"""Application configuration loaded from environment variables (.env via python-dotenv).

No credentials are hardcoded here. Every secret comes from the environment.
"""

import os
from pathlib import Path
from urllib.parse import quote_plus

from dotenv import load_dotenv


BASE_DIR = Path(__file__).resolve().parents[2]
load_dotenv(BASE_DIR / ".env")


_PLACEHOLDERS = {
    "sk-your-key-here",
    "your_mysql_user",
    "your_mysql_password",
    "change-me-to-a-long-random-string",
}


def _env(name: str, default: str | None = None) -> str | None:
    value = os.getenv(name)

    if value in (None, "") or value in _PLACEHOLDERS:
        return default

    return value


def _normalize_postgres_url(url: str) -> str:
    """Normalize PostgreSQL URLs for SQLAlchemy."""
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]

    if url.startswith("postgresql://"):
        url = "postgresql+psycopg2://" + url[len("postgresql://"):]

    return url


def build_database_uri(database_name: str | None = None) -> str:
    """Build the database connection URI."""

    # PostgreSQL (local or Render)
    if database_name is None:
        database_url = _env("DATABASE_URL")

        if database_url:
            return _normalize_postgres_url(database_url)

    # Local MySQL configuration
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

    SQLALCHEMY_ENGINE_OPTIONS = {
        "pool_pre_ping": True,
        "pool_recycle": 280,
        "hide_parameters": True,
    }

    # Authentication
    AUTH_REQUIRED = (
        (_env("AUTH_REQUIRED", "true") or "true").lower() == "true"
    )

    AUTH_TOKEN_TTL_HOURS = float(
        _env("AUTH_TOKEN_TTL_HOURS", "12")
    )

    # Signs JWT access tokens. Optional: falls back to SECRET_KEY. Changing it signs everyone out.
    JWT_SECRET_KEY = _env("JWT_SECRET_KEY")

    # Public sign-up (POST /api/v1/auth/register). Every new account can use the AI features, which
    # spend OPENAI_API_KEY credits: set REGISTRATION_ENABLED=false to allow only existing accounts.
    REGISTRATION_ENABLED = (
        (_env("REGISTRATION_ENABLED", "true") or "true").lower() == "true"
    )

    LOGIN_MAX_ATTEMPTS = int(
        _env("LOGIN_MAX_ATTEMPTS", "5")
    )

    LOGIN_LOCKOUT_MINUTES = int(
        _env("LOGIN_LOCKOUT_MINUTES", "15")
    )

    # Default admin account, created by `flask auth init-admin` only if it does not exist yet.
    # The password is read from the environment (Render: dashboard env var), hashed, and never logged.
    ADMIN_USERNAME = (_env("ADMIN_USERNAME", "admin") or "admin").strip().lower()
    ADMIN_PASSWORD = _env("ADMIN_PASSWORD")
    ADMIN_NAME = _env("ADMIN_NAME", "Admin")
    # Fallback when ADMIN_PASSWORD is unset. Development only: production has none.
    DEFAULT_ADMIN_PASSWORD = None

    # Long-term personal memory: extract durable facts from chat messages (memory_extraction.py).
    MEMORY_AUTO_EXTRACT = (_env("MEMORY_AUTO_EXTRACT", "true") or "true").lower() == "true"
    # Use the AI provider for extraction (falls back to built-in rules when it is unavailable).
    MEMORY_AI_EXTRACTION = (_env("MEMORY_AI_EXTRACTION", "true") or "true").lower() == "true"

    # AI provider (app/services/ai_service.py): "gemini" or "openai". Empty = Gemini when GEMINI_API_KEY
    # is set, otherwise OpenAI. Keys stay on the server; the frontend never sees them.
    AI_PROVIDER = (_env("AI_PROVIDER", "") or "").strip().lower()

    # Google Gemini (official google-genai SDK). GEMINI_MODEL must be a model this key can use:
    # `flask --app app ai check` lists them and sends a test request.
    GEMINI_API_KEY = _env("GEMINI_API_KEY")
    GEMINI_MODEL = (_env("GEMINI_MODEL", "") or "").strip() or None
    GEMINI_TIMEOUT_SECONDS = float(_env("GEMINI_TIMEOUT_SECONDS", "25") or "25")

    # OpenAI configuration
    OPENAI_API_KEY = _env("OPENAI_API_KEY")
    OPENAI_MODEL = _env("OPENAI_MODEL", "gpt-4o-mini")

    OPENAI_TIMEOUT_SECONDS = float(
        _env("OPENAI_TIMEOUT_SECONDS", "20")
    )

    # Upload configuration
    UPLOAD_FOLDER = str(
        (
            BASE_DIR / (
                _env("UPLOAD_FOLDER", "uploads") or "uploads"
            )
        ).resolve()
    )

    MAX_CONTENT_LENGTH = (
        int(_env("MAX_UPLOAD_MB", "10")) * 1024 * 1024
    )

    ALLOWED_UPLOAD_EXTENSIONS = {
        "pdf",
        "xlsx",
        "csv",
        "docx",
    }

    # Tracking configuration
    TRACKING_START_HOUR = int(
        _env("TRACKING_START_HOUR", "9")
    )

    TRACKING_END_HOUR = int(
        _env("TRACKING_END_HOUR", "21")
    )

    # Scheduler configuration
    SCHEDULER_ENABLED = (
        (_env("SCHEDULER_ENABLED", "true") or "true").lower()
        == "true"
    )

    # --------------------------------------------------
    # CORS CONFIGURATION
    # --------------------------------------------------

    # Supports multiple frontend URLs separated by commas.
    # Render environment variable CORS_ORIGINS overrides defaults.

    CORS_ORIGINS = [
        origin.strip().rstrip("/")
        for origin in (
            _env(
                "CORS_ORIGINS",
                "http://localhost:4200,http://localhost:58303"
            ) or ""
        ).split(",")
        if origin.strip()
    ]

    LOG_LEVEL = _env("LOG_LEVEL", "INFO")

    JSON_SORT_KEYS = False


class DevelopmentConfig(BaseConfig):
    DEBUG = True
    # Local development login admin / 1234 (ignored on Render, see `flask auth init-admin`).
    DEFAULT_ADMIN_PASSWORD = "1234"


class ProductionConfig(BaseConfig):
    DEBUG = False


def _test_database_uri() -> str:
    """Get a separate database URI for testing."""

    url = _env("TEST_DATABASE_URL")

    if url:
        return _normalize_postgres_url(url)

    return build_database_uri(
        _env(
            "TEST_DATABASE_NAME",
            "personal_ai_assistant_test"
        )
    )


class TestingConfig(BaseConfig):

    TESTING = True

    SCHEDULER_ENABLED = False

    SQLALCHEMY_DATABASE_URI = _test_database_uri()

    SECRET_KEY = "test-secret-key"

    OPENAI_API_KEY = "test-key-not-used"
    # Tests never call a real AI API (a GEMINI_API_KEY in the developer's .env must not be used).
    AI_PROVIDER = "openai"
    GEMINI_API_KEY = None
    GEMINI_MODEL = None

    TIMEZONE = "Asia/Kolkata"

    TRACKING_START_HOUR = 9
    TRACKING_END_HOUR = 21

    CORS_ORIGINS = [
        "http://localhost:4200",
        "http://localhost:58303",
    ]

    AUTH_REQUIRED = False

    # Tests queue fake AI responses in order; extraction uses the deterministic rules unless a test enables it.
    MEMORY_AI_EXTRACTION = False


CONFIG_BY_NAME = {
    "development": DevelopmentConfig,
    "production": ProductionConfig,
    "testing": TestingConfig,
}


def get_config(name: str | None = None):
    name = name or _env("FLASK_ENV", "development")

    return CONFIG_BY_NAME.get(
        name,
        DevelopmentConfig
    )

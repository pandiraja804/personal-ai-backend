"""Pytest fixtures. Tests run against the MySQL database `personal_ai_assistant_test` (migrated via Alembic).

Every table is truncated before each test, so tests are isolated. The main database is never touched.
"""
import os
import sys
from datetime import datetime

import pytest
from sqlalchemy import text

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["SCHEDULER_ENABLED"] = "false"

from app import create_app  # noqa: E402
from app.extensions import db  # noqa: E402
from app.models import User  # noqa: E402
from app.utils import datetime_utils  # noqa: E402


@pytest.fixture(scope="session")
def app(tmp_path_factory):
    application = create_app("testing")
    application.config["UPLOAD_FOLDER"] = str(tmp_path_factory.mktemp("uploads"))
    db_name = application.config["SQLALCHEMY_DATABASE_URI"].rsplit("/", 1)[-1].split("?")[0]
    assert db_name.endswith("_test"), "Refusing to run tests against a non-test database"
    with application.app_context():
        from flask_migrate import upgrade
        upgrade()
    return application


@pytest.fixture(autouse=True)
def clean_db(app):
    with app.app_context():
        tables = [t.name for t in reversed(db.metadata.sorted_tables)]
        if db.engine.dialect.name == "postgresql":
            # One statement; RESTART IDENTITY resets ids to 1 like MySQL's TRUNCATE (tests rely on user id 1).
            quoted = ", ".join(f'"{t}"' for t in tables)
            db.session.execute(text(f"TRUNCATE TABLE {quoted} RESTART IDENTITY CASCADE"))
        else:
            db.session.execute(text("SET FOREIGN_KEY_CHECKS=0"))
            for t in tables:
                db.session.execute(text(f"TRUNCATE TABLE `{t}`"))
            db.session.execute(text("SET FOREIGN_KEY_CHECKS=1"))
        db.session.commit()
        db.session.remove()
    datetime_utils.freeze_now(None)
    yield
    datetime_utils.freeze_now(None)


@pytest.fixture
def ctx(app):
    with app.app_context():
        yield
        db.session.remove()


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def user(ctx):
    u = User(name="Test User", email="test@example.com")
    db.session.add(u)
    db.session.commit()
    return u


@pytest.fixture
def freeze():
    """freeze('2026-12-03 13:05') freezes local Asia/Kolkata time."""
    from zoneinfo import ZoneInfo

    def _freeze(value: str):
        dt = datetime.strptime(value, "%Y-%m-%d %H:%M").replace(tzinfo=ZoneInfo("Asia/Kolkata"))
        datetime_utils.freeze_now(dt)
        return dt

    return _freeze


class FakeAI:
    """Deterministic stand-in for AIService. Queue JSON/text responses per method."""

    def __init__(self):
        self.json_responses: list = []
        self.text_responses: list = []
        self.calls: list = []
        self.available = True

    def is_available(self):
        return self.available

    def chat_json(self, system_prompt, messages, schema_hint=None, **kw):
        self.calls.append(("json", system_prompt, messages))
        if not self.json_responses:
            from app.utils.errors import AIServiceError
            raise AIServiceError("No fake JSON response queued")
        r = self.json_responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    def chat_text(self, system_prompt, messages, **kw):
        self.calls.append(("text", system_prompt, messages))
        if not self.text_responses:
            return "OK (fake AI reply)"
        r = self.text_responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


@pytest.fixture
def fake_ai(app, monkeypatch):
    from app.services import ai_service

    fake = FakeAI()
    monkeypatch.setattr(ai_service, "_instance", fake)
    return fake

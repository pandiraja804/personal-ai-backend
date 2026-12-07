"""Batch A: database error mapping, health schema check, case-insensitive duplicates, AI outage breaker."""
import httpx2  # the HTTP client the installed openai SDK uses
import openai
import pytest
from sqlalchemy.exc import ProgrammingError

from app.extensions import db
from app.services import ai_service, memory_service
from app.utils.errors import AIServiceError, describe_db_error, is_missing_column, is_missing_table

ITEM = {"date": "2026-12-04", "start_time": "09:00", "end_time": "10:00", "activity": "Gym"}


@pytest.fixture
def now(freeze):
    freeze("2026-12-03 10:00")


def test_recreating_a_deleted_manual_item_is_409_not_500(client, now):
    first = client.post("/api/v1/schedules/items", json=ITEM)
    assert first.status_code == 201
    item_id = first.get_json()["data"]["item"]["id"]
    assert client.delete(f"/api/v1/schedules/items/{item_id}").status_code == 200
    # Same original date/start/activity in the same manual plan violates uq_schedule_items_plan_original.
    again = client.post("/api/v1/schedules/items", json=ITEM)
    assert again.status_code == 409
    assert again.get_json()["error"]["code"] == "CONFLICT" and again.get_json()["success"] is False
    # The session was rolled back: the API keeps working.
    assert client.get("/api/v1/schedules", query_string={"date": "2026-12-04"}).status_code == 200


def test_duplicate_detection_is_case_insensitive(client, now):
    assert client.post("/api/v1/schedules/items", json=ITEM).status_code == 201
    dup = client.post("/api/v1/schedules/items", json={**ITEM, "activity": "  gym "})
    assert dup.status_code == 409


class _Orig(Exception):
    pass


def _programming_error(pgcode=None, args=()):
    orig = _Orig(*args)
    if pgcode:
        orig.pgcode = pgcode
    return ProgrammingError("SELECT 1", {"secret": "chat text"}, orig)


def test_missing_table_is_detected_for_postgresql_and_mysql():
    assert is_missing_table(_programming_error(pgcode="42P01"))
    assert is_missing_table(_programming_error(args=(1146, "Table 'x.users' doesn't exist")))
    assert not is_missing_table(_programming_error(pgcode="42601"))


def test_missing_table_returns_503_schema_missing(client, monkeypatch):
    def boom(*a, **k):
        raise _programming_error(pgcode="42P01", args=('relation "personal_memories" does not exist',))

    monkeypatch.setattr(memory_service, "list_memories", boom)
    r = client.get("/api/v1/memory/memories")
    assert r.status_code == 503 and r.get_json()["error"]["code"] == "DB_SCHEMA_MISSING"


def test_missing_column_is_detected_for_postgresql_and_mysql():
    assert is_missing_column(_programming_error(pgcode="42703"))
    assert is_missing_column(_programming_error(args=(1054, "Unknown column 'users.password_hash'")))
    assert not is_missing_column(_programming_error(pgcode="42P01"))


def test_unmigrated_auth_columns_return_503_not_500(client, monkeypatch):
    """Regression: login against a database without the auth migration (no users.password_hash) was an
    opaque HTTP 500. It must report the outdated schema instead."""
    def boom(*a, **k):
        raise _programming_error(pgcode="42703", args=("column users.password_hash does not exist",))

    monkeypatch.setattr(db.session, "scalar", boom)
    r = client.post("/api/v1/auth/login", json={"email": "a@example.com", "password": "whatever-123"})
    assert r.status_code == 503 and r.get_json()["error"]["code"] == "DB_SCHEMA_MISSING"


def test_health_reports_schema_up_to_date(client):
    data = client.get("/api/v1/health").get_json()["data"]
    assert data["schema_head"] and data["schema_revision"] == data["schema_head"]
    assert data["schema_up_to_date"] is True


def test_other_programming_errors_stay_500_without_leaking_sql(client, monkeypatch):
    monkeypatch.setattr(memory_service, "list_memories",
                        lambda *a, **k: (_ for _ in ()).throw(_programming_error(pgcode="42601")))
    r = client.get("/api/v1/memory/memories")
    assert r.status_code == 500 and r.get_json()["error"]["code"] == "INTERNAL_ERROR"
    assert "SELECT" not in r.get_data(as_text=True)


def test_db_error_log_line_hides_parameters_and_passwords(app):
    with app.app_context():
        line = describe_db_error(_programming_error(args=("password=hunter2 postgresql://u:pw@h/db",)))
    assert "hunter2" not in line and ":pw@" not in line and "chat text" not in line


def test_engine_hides_bound_parameters(app):
    assert app.config["SQLALCHEMY_ENGINE_OPTIONS"]["hide_parameters"] is True


def test_health_reports_schema_revision(client):
    data = client.get("/api/v1/health").get_json()["data"]
    assert data["status"] == "ok" and data["schema_revision"]


class _FailingCompletions:
    def __init__(self):
        self.calls = 0

    def create(self, **kwargs):
        self.calls += 1
        raise openai.APIConnectionError(request=httpx2.Request("POST", "https://api.openai.com/v1/chat"))


def test_ai_outage_breaker_fails_fast_after_connection_error(app):
    svc = ai_service.AIService(api_key="sk-test", model="gpt-test", timeout=1)
    completions = _FailingCompletions()
    svc._client = type("C", (), {"chat": type("Ch", (), {"completions": completions})()})()
    with app.app_context():
        with pytest.raises(AIServiceError):
            svc.chat_text("sys", [{"role": "user", "content": "hi"}])
        assert svc.is_available() is False  # callers switch to offline answers
        with pytest.raises(AIServiceError):
            svc.chat_text("sys", [{"role": "user", "content": "hi"}])
    assert completions.calls == 1  # second call never waited on the network
    svc._outage_until = 0
    assert svc.is_available() is True

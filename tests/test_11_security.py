"""Audit: input validation, error handling, data isolation between users, and security probes."""
import io
import os

import pytest

from app.extensions import db
from app.models import User
from tests.sample_files import csv_bytes
from tests.test_03_schedule import SAMPLE_ROWS, upload_and_approve

U2 = {"X-User-Id": "2"}


@pytest.fixture
def two_users_with_data(client, app, fake_ai, freeze):
    """User 1 owns one of every resource; user 2 exists but owns nothing."""
    freeze("2026-12-03 10:05")
    upload_and_approve(client)
    with app.app_context():
        db.session.add(User(id=2, name="Other user"))
        db.session.commit()
    ids = {}
    ids["item"] = client.get("/api/v1/schedules/today").get_json()["data"]["items"][0]["id"]
    ids["plan"] = client.get("/api/v1/schedules/plans").get_json()["data"][0]["id"]
    ids["doc"] = client.get("/api/v1/schedules/documents").get_json()["data"][0]["id"]
    ids["goal"] = client.post("/api/v1/activities/goals", json={"goals": ["g1"]}).get_json()["data"]["created"][0]["id"]
    fake_ai.json_responses.append({"category": "learning", "confidence": 0.9})
    ids["activity"] = client.post("/api/v1/activities/checkins", json={"response": "Studied"}).get_json()["data"]["id"]
    ids["memory"] = client.post("/api/v1/memory/memories", json={"category": "goal", "content": "secret goal"}).get_json()["data"]["id"]
    ids["session"] = client.post("/api/v1/chat/sessions", json={}).get_json()["data"]["id"]
    ids["action"] = client.post("/api/v1/assistant/schedule-update", json={
        "activity": "Lunch", "new_start_time": "13:30"}).get_json()["data"]["action"]["id"]
    freeze("2026-12-03 11:05")  # 10-11 slot is now due -> a check-in prompt notification exists
    client.post("/api/v1/scheduler/run")
    ids["notification"] = client.get("/api/v1/notifications").get_json()["data"][0]["id"]
    return ids


ISOLATION_CASES = [
    ("GET", "/api/v1/schedules/items/{item}", None),
    ("PATCH", "/api/v1/schedules/items/{item}", {"activity": "hijack"}),
    ("DELETE", "/api/v1/schedules/items/{item}", {}),
    ("PATCH", "/api/v1/schedules/plans/{plan}", {"is_active": False}),
    ("GET", "/api/v1/schedules/documents/{doc}/preview", None),
    ("POST", "/api/v1/schedules/documents/{doc}/reject", {}),
    ("PATCH", "/api/v1/activities/goals/{goal}", {"status": "achieved"}),
    ("DELETE", "/api/v1/activities/goals/{goal}", None),
    ("GET", "/api/v1/activities/{activity}", None),
    ("PUT", "/api/v1/activities/{activity}", {"category": "break"}),
    ("GET", "/api/v1/memory/memories/{memory}", None),
    ("PATCH", "/api/v1/memory/memories/{memory}", {"importance": 1}),
    ("DELETE", "/api/v1/memory/memories/{memory}", None),
    ("GET", "/api/v1/chat/sessions/{session}/messages", None),
    ("DELETE", "/api/v1/chat/sessions/{session}", None),
    ("POST", "/api/v1/chat/messages", {"message": "hi", "session_id": "{session}"}),
    ("POST", "/api/v1/assistant/actions/{action}/confirm", None),
    ("POST", "/api/v1/notifications/{notification}/read", None),
]


@pytest.mark.parametrize("method,path,body", ISOLATION_CASES)
def test_user_cannot_access_other_users_records(client, two_users_with_data, method, path, body):
    ids = two_users_with_data
    url = path.format(**ids)
    if body and isinstance(body.get("session_id"), str):
        body = {**body, "session_id": int(body["session_id"].format(**ids))}
    r = client.open(url, method=method, json=body, headers=U2) if body is not None else client.open(url, method=method, headers=U2)
    assert r.status_code == 404, (url, r.get_json())


def test_list_endpoints_do_not_leak_other_users_data(client, two_users_with_data):
    for path in ("/api/v1/schedules/today", "/api/v1/schedules/plans", "/api/v1/schedules/documents",
                 "/api/v1/activities/goals", "/api/v1/activities/history", "/api/v1/memory/memories",
                 "/api/v1/chat/sessions", "/api/v1/schedules/changes",
                 "/api/v1/chat/history/search?q=secret"):
        data = client.get(path, headers=U2).get_json()["data"]
        items = data.get("items", []) if isinstance(data, dict) else data
        assert items == [], (path, data)
    # the scheduler legitimately prompts user 2 too, but never with user 1's notifications
    u2_notes = client.get("/api/v1/notifications", headers=U2).get_json()["data"]
    assert two_users_with_data["notification"] not in [n["id"] for n in u2_notes]
    u1_ids = {n["id"] for n in client.get("/api/v1/notifications").get_json()["data"]}
    assert u1_ids.isdisjoint(n["id"] for n in u2_notes)
    # user 1's data is intact after all user-2 attempts
    assert client.get("/api/v1/memory/memories").get_json()["data"][0]["content"] == "secret goal"


@pytest.mark.parametrize("header,code", [("abc", 422), ("999", 404), ("-1", 404), ("1 OR 1=1", 422)])
def test_invalid_user_header(client, header, code):
    assert client.get("/api/v1/memory/memories", headers={"X-User-Id": header}).status_code == code


def test_sql_injection_strings_are_inert(client, fake_ai):
    evil = "x'; DROP TABLE users; --"
    assert client.post("/api/v1/memory/memories", json={"category": "other", "content": evil}).status_code == 201
    assert client.get(f"/api/v1/memory/memories?q={evil}").get_json()["data"][0]["content"] == evil
    assert client.get("/api/v1/chat/history/search?q=' OR '1'='1").status_code == 200
    assert client.get("/api/v1/health").get_json()["data"]["database"] == "connected"
    assert len(client.get("/api/v1/memory/memories").get_json()["data"]) == 1


def test_like_wildcards_are_literal(client):
    client.post("/api/v1/memory/memories", json={"category": "other", "content": "plain text"})
    client.post("/api/v1/memory/memories", json={"category": "other", "content": "100% done"})
    assert [m["content"] for m in client.get("/api/v1/memory/memories?q=%25").get_json()["data"]] == ["100% done"]
    assert client.get("/api/v1/memory/memories?q=_").get_json()["data"] == []


def test_upload_path_traversal_filename_is_neutralised(client, app):
    r = client.post("/api/v1/schedules/upload", content_type="multipart/form-data",
                    data={"file": (io.BytesIO(csv_bytes(SAMPLE_ROWS)), "../../..\\evil.csv")})
    d = r.get_json()["data"]
    assert r.status_code == 201 and ".." not in d["original_filename"] and "/" not in d["original_filename"]
    stored = os.listdir(app.config["UPLOAD_FOLDER"])
    assert all(len(f) == 36 and f.endswith(".csv") for f in stored if f.endswith(".csv"))  # uuid4 hex + ext


def test_oversized_upload_rejected_with_json(client, app):
    big = b"a,b\n" * (app.config["MAX_CONTENT_LENGTH"] // 4 + 10)
    r = client.post("/api/v1/schedules/upload", content_type="multipart/form-data",
                    data={"file": (io.BytesIO(big), "big.csv")})
    assert r.status_code == 413 and r.get_json()["success"] is False


def test_wrong_method_and_malformed_json(client):
    r = client.put("/api/v1/health")
    assert r.status_code == 405 and r.get_json()["success"] is False
    r = client.post("/api/v1/memory/memories", data="{bad json", content_type="application/json")
    assert r.status_code == 422
    r = client.post("/api/v1/memory/memories", json=["not", "an", "object"])
    assert r.status_code == 422


def test_pagination_limits_enforced(client):
    assert client.get("/api/v1/chat/sessions?limit=100000").status_code == 422
    assert client.get("/api/v1/chat/sessions?offset=-1").status_code == 422


def test_unhandled_error_hides_internal_details(client, monkeypatch):
    from app.services import memory_service

    def boom(*a, **k):
        raise RuntimeError("db password=hunter2 at /internal/path")

    monkeypatch.setattr(memory_service, "list_memories", boom)
    r = client.get("/api/v1/memory/memories")
    body = r.get_data(as_text=True)
    assert r.status_code == 500 and "hunter2" not in body and "Traceback" not in body
    assert r.get_json()["error"]["code"] == "INTERNAL_ERROR"


def test_no_secrets_in_responses(client, app):
    body = client.get("/api/v1/health").get_data(as_text=True) + client.get("/api/v1/scheduler/status").get_data(as_text=True)
    for secret in (app.config["SECRET_KEY"], app.config["OPENAI_API_KEY"], os.getenv("DATABASE_PASSWORD") or "\x00"):
        assert secret not in body


def test_cors_only_allows_configured_origin(client):
    ok = client.get("/api/v1/health", headers={"Origin": "http://localhost:4200"})
    bad = client.get("/api/v1/health", headers={"Origin": "http://evil.example"})
    assert ok.headers.get("Access-Control-Allow-Origin") == "http://localhost:4200"
    assert "Access-Control-Allow-Origin" not in bad.headers


def test_responses_are_json_not_html(client):
    r = client.post("/api/v1/memory/memories", json={"category": "other", "content": "<script>alert(1)</script>"})
    assert r.content_type.startswith("application/json")

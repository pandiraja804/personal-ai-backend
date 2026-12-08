"""Sign-up (POST /auth/register) and sign-in with the new account: validation, duplicates, hashing,
last_login_at, JWT session, data isolation between accounts."""
import pytest
from sqlalchemy import select

from app.extensions import db
from app.models import User
from app.utils import auth

URL = "/api/v1/auth/register"
GOOD = {"username": "Asha_K", "email": "Asha@Example.com", "full_name": "  Asha   Kumar ",
        "password": "SecurePassword123", "confirm_password": "SecurePassword123"}


@pytest.fixture
def auth_on(app):
    old = app.config["AUTH_REQUIRED"], app.config.get("REGISTRATION_ENABLED", True)
    app.config["AUTH_REQUIRED"] = True
    app.config["REGISTRATION_ENABLED"] = True
    auth._failures.clear()
    yield
    app.config["AUTH_REQUIRED"], app.config["REGISTRATION_ENABLED"] = old
    auth._failures.clear()


def register(client, **overrides):
    return client.post(URL, json={**GOOD, **overrides})


def login(client, username, password="SecurePassword123"):
    return client.post("/api/v1/auth/login", json={"username": username, "password": password})


def bearer(r):
    return {"Authorization": f"Bearer {r.get_json()['data']['access_token']}"}


def test_register_creates_a_hashed_normalised_account(client, ctx, auth_on):
    r = register(client)
    assert r.status_code == 201
    body = r.get_json()
    assert body["success"] is True and body["message"] == "Account created successfully"
    user = body["data"]["user"]
    assert user["username"] == "asha_k" and user["email"] == "asha@example.com"
    assert user["full_name"] == "Asha Kumar" and user["role"] == "user"
    assert user["is_active"] is True and user["is_verified"] is False and user["uuid"]
    assert "password" not in r.get_data(as_text=True) and "password_hash" not in user

    row = db.session.scalar(select(User).where(User.username == "asha_k"))
    assert row.password_hash and row.password_hash != GOOD["password"]
    assert row.password_hash.startswith(("scrypt:", "pbkdf2:"))
    assert auth.verify_password(row.password_hash, GOOD["password"])


@pytest.mark.parametrize("overrides, field", [
    ({"username": "asha_k"}, "username"),          # same username
    ({"username": "ASHA_K"}, "username"),          # same username, other case
    ({"username": "someone", "email": "ASHA@example.com"}, "email"),  # same email, other case
])
def test_duplicates_are_rejected_with_409(client, ctx, auth_on, overrides, field):
    assert register(client).status_code == 201
    r = register(client, **overrides)
    assert r.status_code == 409
    err = r.get_json()["error"]
    assert err["code"] == "CONFLICT" and field in err["details"]["fields"]
    assert db.session.query(User).count() == 1


@pytest.mark.parametrize("overrides, field", [
    ({"username": ""}, "username"),
    ({"username": "a b"}, "username"),
    ({"username": "x@y.com"}, "username"),
    ({"email": ""}, "email"),
    ({"email": "not-an-email"}, "email"),
    ({"password": "", "confirm_password": ""}, "password"),
    ({"password": "short1", "confirm_password": "short1"}, "password"),
    ({"password": "onlyletters", "confirm_password": "onlyletters"}, "password"),
    ({"password": "12345678901", "confirm_password": "12345678901"}, "password"),
    ({"password": "asha_k2024!", "confirm_password": "asha_k2024!"}, "password"),  # contains username
    ({"confirm_password": "SecurePassword124"}, "confirm_password"),
    ({"confirm_password": ""}, "confirm_password"),
])
def test_invalid_input_is_rejected_with_422(client, ctx, auth_on, overrides, field):
    r = register(client, **overrides)
    assert r.status_code == 422
    assert field in r.get_json()["error"]["details"]["fields"]
    assert db.session.query(User).count() == 0


def test_missing_body_and_missing_full_name(client, ctx, auth_on):
    assert client.post(URL, data="nope", content_type="application/json").status_code == 422
    r = register(client, full_name=None)
    assert r.status_code == 201 and r.get_json()["data"]["user"]["full_name"] == "asha_k"


def test_register_can_be_disabled(app, client, ctx, auth_on):
    app.config["REGISTRATION_ENABLED"] = False
    r = register(client)
    assert r.status_code == 403 and r.get_json()["error"]["code"] == "REGISTRATION_DISABLED"


def test_register_refused_when_tokens_are_not_required(app, client, ctx, auth_on):
    app.config["AUTH_REQUIRED"] = False
    assert register(client).status_code == 403


def test_new_account_signs_in_by_username_or_email(client, ctx, auth_on):
    register(client)
    for identifier in ("asha_k", "ASHA_K", "asha@example.com", " Asha@Example.com "):
        r = login(client, identifier)
        assert r.status_code == 200, identifier
        body = r.get_json()
        assert body["message"] == "Login successful"
        data = body["data"]
        assert data["token_type"] == "Bearer" and data["expires_in"] > 0
        assert data["access_token"] == data["token"] and data["access_token"].count(".") == 2  # a JWT
        assert data["user"]["username"] == "asha_k"
    me = client.get("/api/v1/auth/me", headers=bearer(r)).get_json()["data"]
    assert me["email"] == "asha@example.com" and me["last_login_at"]
    assert db.session.scalar(select(User.last_login_at).where(User.username == "asha_k")) is not None


def test_wrong_and_unknown_credentials_and_empty_fields(client, ctx, auth_on):
    register(client)
    a = login(client, "asha_k", "WrongPassword1")
    b = login(client, "nobody", "SecurePassword123")
    assert a.status_code == b.status_code == 401
    assert a.get_json()["error"]["message"] == b.get_json()["error"]["message"] == "Invalid username or password."
    assert client.post("/api/v1/auth/login", json={"username": "", "password": ""}).status_code == 422
    assert client.post("/api/v1/auth/login", json={}).status_code == 422


def test_failed_login_does_not_update_last_login(client, ctx, auth_on):
    register(client)
    login(client, "asha_k", "WrongPassword1")
    assert db.session.scalar(select(User.last_login_at).where(User.username == "asha_k")) is None


def test_two_registered_users_cannot_see_each_others_data(client, ctx, auth_on):
    register(client)
    register(client, username="ravi", email="ravi@example.com", password="AnotherPass987",
             confirm_password="AnotherPass987")
    asha, ravi = bearer(login(client, "asha_k")), bearer(login(client, "ravi", "AnotherPass987"))
    r = client.post("/api/v1/memory/memories", headers=asha,
                    json={"category": "goal", "title": "Private goal", "content": "Only Asha"})
    assert r.status_code == 201
    mid = r.get_json()["data"]["id"]
    assert client.get(f"/api/v1/memory/memories/{mid}", headers=ravi).status_code == 404
    assert client.get("/api/v1/memory/memories", headers=ravi).get_json()["data"] == []
    assert client.get("/api/v1/memory/memories", headers=asha).get_json()["data"][0]["id"] == mid


def test_logout_then_token_is_denied(client, ctx, auth_on):
    register(client)
    headers = bearer(login(client, "asha_k"))
    assert client.get("/api/v1/auth/me", headers=headers).status_code == 200
    assert client.post("/api/v1/auth/logout", headers=headers).status_code == 200
    assert client.get("/api/v1/auth/me", headers=headers).status_code == 401
    assert client.get("/api/v1/memory/memories").status_code == 401  # no token at all


def test_register_preflight_from_the_frontend(client):
    r = client.options(URL, headers={"Origin": "http://localhost:4200", "Access-Control-Request-Method": "POST",
                                     "Access-Control-Request-Headers": "content-type"})
    assert r.headers.get("Access-Control-Allow-Origin") == "http://localhost:4200"


def test_lagging_id_sequence_is_not_reported_as_a_duplicate(client, ctx, auth_on):
    """users.id sequence behind an existing row (rows imported with explicit ids): the failed insert is a
    retryable server error, never a false "username taken"; the retry then succeeds."""
    from sqlalchemy import text

    if db.engine.dialect.name != "postgresql":
        pytest.skip("PostgreSQL sequences")
    db.session.add(User(id=1, name="Imported"))
    db.session.commit()
    db.session.execute(text("SELECT setval(pg_get_serial_sequence('users', 'id'), 1, false)"))  # next id = 1
    db.session.commit()
    r = register(client)
    assert r.status_code == 500 and r.get_json()["error"]["code"] == "REGISTRATION_FAILED"
    assert register(client).status_code == 201


def test_migration_resyncs_the_users_id_sequence(app, ctx):
    from sqlalchemy import text

    if db.engine.dialect.name != "postgresql":
        pytest.skip("PostgreSQL sequences")
    db.session.add(User(id=5, name="Imported"))
    db.session.commit()
    db.session.execute(text("SELECT setval(pg_get_serial_sequence('users', 'id'), 1, false)"))
    db.session.commit()
    db.session.execute(text("SELECT setval(pg_get_serial_sequence('users', 'id'), MAX(id)) FROM users "
                            "HAVING MAX(id) IS NOT NULL"))  # the statement the migration runs
    db.session.add(User(name="New"))
    db.session.commit()
    assert db.session.scalar(select(User.id).where(User.name == "New")) == 6


def test_database_outage_during_login_is_a_clear_503(client, ctx, auth_on, monkeypatch):
    from sqlalchemy.exc import OperationalError

    def down(*_a, **_k):
        raise OperationalError("SELECT 1", {}, Exception("connection refused"))

    monkeypatch.setattr(db.session, "scalar", down)
    r = login(client, "asha_k")
    assert r.status_code == 503 and r.get_json()["error"]["code"] == "DB_UNAVAILABLE"
    assert "connection refused" not in r.get_data(as_text=True)  # driver detail stays in the server log

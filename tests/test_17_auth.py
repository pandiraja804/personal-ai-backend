"""Authentication: login, bearer tokens, revocation, throttling, and X-User-Id no longer trusted."""
import pytest

from app.extensions import db
from app.models import User
from app.utils import auth
from app.utils.auth import hash_password

EMAIL, PASSWORD = "owner@example.com", "correct horse battery"


@pytest.fixture
def auth_on(app):
    """Run with AUTH_REQUIRED (the production default) and a clean login throttle."""
    old = app.config["AUTH_REQUIRED"]
    app.config["AUTH_REQUIRED"] = True
    auth._failures.clear()
    yield
    app.config["AUTH_REQUIRED"] = old
    auth._failures.clear()


@pytest.fixture
def owner(ctx):
    u = User(name="Owner", email=EMAIL, password_hash=hash_password(PASSWORD))
    db.session.add(u)
    db.session.add(User(name="Someone else", email="other@example.com", password_hash=hash_password("other-pass-123")))
    db.session.commit()
    return u.id


def login(client, email=EMAIL, password=PASSWORD):
    return client.post("/api/v1/auth/login", json={"email": email, "password": password})


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def test_login_returns_token_and_me_works(client, auth_on, owner):
    r = login(client, email="  OWNER@example.com ")  # email is case/space-insensitive
    body = r.get_json()
    assert r.status_code == 200 and body["data"]["token_type"] == "Bearer"
    assert body["data"]["expires_in"] == 12 * 3600 and body["data"]["user"]["id"] == owner
    assert "password" not in r.get_data(as_text=True)
    me = client.get("/api/v1/auth/me", headers=bearer(body["data"]["token"]))
    assert me.status_code == 200 and me.get_json()["data"]["email"] == EMAIL


def test_protected_endpoints_require_a_token(client, auth_on, owner):
    for path in ("/api/v1/notifications", "/api/v1/memory/memories", "/api/v1/schedules/today", "/api/v1/auth/me"):
        r = client.get(path)
        assert r.status_code == 401 and r.get_json()["error"]["code"] == "UNAUTHORIZED", path
    # The legacy header alone is not accepted any more.
    assert client.get("/api/v1/notifications", headers={"X-User-Id": "1"}).status_code == 401
    # /health stays public (Render health check).
    assert client.get("/api/v1/health").status_code == 200


def test_x_user_id_cannot_override_the_token(client, auth_on, owner):
    token = login(client).get_json()["data"]["token"]
    other_id = owner + 1
    r = client.get("/api/v1/auth/me", headers={**bearer(token), "X-User-Id": str(other_id)})
    assert r.get_json()["data"]["id"] == owner


def test_wrong_password_and_unknown_email_look_the_same(client, auth_on, owner):
    a, b = login(client, password="wrong-password"), login(client, email="nobody@example.com")
    assert a.status_code == b.status_code == 401
    assert a.get_json()["error"] == b.get_json()["error"]


def test_login_is_throttled_after_repeated_failures(client, auth_on, owner):
    for _ in range(5):
        assert login(client, password="nope-nope").status_code == 401
    r = login(client)  # even the right password is refused during the lockout
    assert r.status_code == 429 and r.get_json()["error"]["code"] == "TOO_MANY_ATTEMPTS"


def test_tampered_expired_and_malformed_tokens_are_rejected(client, auth_on, owner, monkeypatch):
    token = login(client).get_json()["data"]["token"]
    assert client.get("/api/v1/auth/me", headers=bearer(token[:-2] + "xx")).status_code == 401
    assert client.get("/api/v1/auth/me", headers={"Authorization": token}).status_code == 401  # no scheme
    assert client.get("/api/v1/auth/me", headers=bearer("not.a.jwt")).status_code == 401
    monkeypatch.setattr(auth, "token_ttl_seconds", lambda: -60)  # issued already expired (beyond the leeway)
    expired = login(client).get_json()["data"]["token"]
    r = client.get("/api/v1/auth/me", headers=bearer(expired))
    assert r.status_code == 401 and "expired" in r.get_json()["error"]["message"]


def test_token_signed_with_another_key_or_algorithm_is_rejected(client, auth_on, owner):
    import time

    import jwt

    now = int(time.time())
    claims = {"sub": str(owner), "tv": 0, "typ": "access", "iss": auth.JWT_ISSUER, "iat": now, "exp": now + 600}
    forged = jwt.encode(claims, "some-other-secret-key-of-enough-length", algorithm="HS256")
    assert client.get("/api/v1/auth/me", headers=bearer(forged)).status_code == 401
    unsigned = jwt.encode(claims, None, algorithm="none")
    assert client.get("/api/v1/auth/me", headers=bearer(unsigned)).status_code == 401


def test_logout_revokes_existing_tokens(client, auth_on, owner):
    token = login(client).get_json()["data"]["token"]
    assert client.post("/api/v1/auth/logout", headers=bearer(token)).status_code == 200
    assert client.get("/api/v1/auth/me", headers=bearer(token)).status_code == 401


def test_change_password(client, auth_on, owner):
    old = login(client).get_json()["data"]["token"]
    bad = client.post("/api/v1/auth/change-password", headers=bearer(old),
                      json={"current_password": "wrong", "new_password": "another long pw"})
    assert bad.status_code == 401
    short = client.post("/api/v1/auth/change-password", headers=bearer(old),
                        json={"current_password": PASSWORD, "new_password": "short"})
    assert short.status_code == 422
    r = client.post("/api/v1/auth/change-password", headers=bearer(old),
                    json={"current_password": PASSWORD, "new_password": "another long pw"})
    assert r.status_code == 200
    new = r.get_json()["data"]["token"]
    assert client.get("/api/v1/auth/me", headers=bearer(old)).status_code == 401
    assert client.get("/api/v1/auth/me", headers=bearer(new)).status_code == 200
    assert login(client).status_code == 401 and login(client, password="another long pw").status_code == 200


def test_inactive_user_cannot_log_in_or_use_token(client, auth_on, owner):
    token = login(client).get_json()["data"]["token"]
    db.session.get(User, owner).is_active = False
    db.session.commit()
    assert client.get("/api/v1/auth/me", headers=bearer(token)).status_code == 401
    # Correct password: told the account is disabled (403); wrong password: the generic 401.
    r = login(client)
    assert r.status_code == 403 and r.get_json()["error"]["code"] == "ACCOUNT_DISABLED"
    assert login(client, password="wrong password").status_code == 401


def test_users_without_a_password_cannot_log_in(client, auth_on, ctx):
    db.session.add(User(name="No password", email="nopw@example.com"))
    db.session.commit()
    assert login(client, email="nopw@example.com", password="anything-at-all").status_code == 401


def test_token_scopes_data_to_its_user(client, auth_on, owner):
    mine = bearer(login(client).get_json()["data"]["token"])
    theirs = bearer(login(client, email="other@example.com", password="other-pass-123").get_json()["data"]["token"])
    r = client.post("/api/v1/memory/memories", headers=mine,
                    json={"category": "goal", "title": "Private goal", "content": "Only mine"})
    assert r.status_code == 201
    mid = r.get_json()["data"]["id"]
    assert client.get(f"/api/v1/memory/memories/{mid}", headers=theirs).status_code == 404
    assert client.get("/api/v1/memory/memories", headers=theirs).get_json()["data"] == []


def test_cli_set_password_assigns_email_and_password(app, ctx):
    db.session.add(User(name="Default User"))
    db.session.commit()
    runner = app.test_cli_runner()
    r = runner.invoke(args=["auth", "set-password", "--email", "Me@Example.com", "--user-id", "1"],
                      input="cli password 1\ncli password 1\n")
    assert r.exit_code == 0, r.output
    assert "cli password 1" not in r.output
    db.session.expire_all()
    u = db.session.get(User, 1)
    assert u.email == "me@example.com" and auth.verify_password(u.password_hash, "cli password 1")
    short = runner.invoke(args=["auth", "set-password", "--email", "me@example.com"], input="short\nshort\n")
    assert short.exit_code != 0


@pytest.mark.parametrize("header", ["authorization", "x-user-id", "content-type"])
def test_cors_preflight_allows_the_headers_the_frontend_sends(client, header):
    """Regression: a missing header in allow_headers fails the browser preflight, and the UI shows
    every request as 'Backend offline'."""
    r = client.options("/api/v1/notifications", headers={
        "Origin": "http://localhost:4200", "Access-Control-Request-Method": "GET",
        "Access-Control-Request-Headers": header})
    assert r.headers.get("Access-Control-Allow-Origin") == "http://localhost:4200"
    assert header in r.headers.get("Access-Control-Allow-Headers", "").lower()


def test_cors_rejects_unknown_origins(client):
    r = client.options("/api/v1/notifications", headers={
        "Origin": "https://evil.example.com", "Access-Control-Request-Method": "GET"})
    assert "Access-Control-Allow-Origin" not in r.headers

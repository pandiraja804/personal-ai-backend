"""Username login and the idempotent default admin account (`flask auth init-admin`)."""
import pytest
from sqlalchemy import func, select

from app.extensions import db
from app.models import ChatSession, User
from app.utils import auth
from app.utils.auth import hash_password


@pytest.fixture
def auth_on(app):
    old = app.config["AUTH_REQUIRED"]
    app.config["AUTH_REQUIRED"] = True
    auth._failures.clear()
    yield
    app.config["AUTH_REQUIRED"] = old
    auth._failures.clear()


@pytest.fixture
def admin_cfg(app, monkeypatch):
    """Development-like settings: admin / default password 1234, not on Render."""
    monkeypatch.delenv("RENDER", raising=False)
    for key, value in {"ADMIN_USERNAME": "admin", "ADMIN_PASSWORD": None, "ADMIN_NAME": "Admin",
                       "DEFAULT_ADMIN_PASSWORD": "1234", "DEBUG": True}.items():
        monkeypatch.setitem(app.config, key, value)
    return app.config


def init_admin(app):
    r = app.test_cli_runner().invoke(args=["auth", "init-admin"])
    assert r.exit_code == 0, r.output
    db.session.expire_all()
    return r.output


def login(client, **body):
    return client.post("/api/v1/auth/login", json=body)


def admins():
    return db.session.scalars(select(User).where(func.lower(User.username) == "admin")).all()


def test_init_admin_adopts_existing_user_1_and_keeps_its_data(app, ctx, client, auth_on, admin_cfg):
    db.session.add(User(name="Default User"))
    db.session.flush()
    db.session.add(ChatSession(user_id=1, title="Existing chat"))
    db.session.commit()

    out = init_admin(app)
    assert "1234" not in out  # the password is never printed
    [admin] = admins()
    assert admin.id == 1 and admin.name == "Default User"
    assert db.session.scalar(select(func.count()).select_from(User)) == 1
    assert db.session.scalar(select(func.count()).select_from(ChatSession)) == 1

    r = login(client, username="admin", password="1234")
    assert r.status_code == 200, r.get_json()
    data = r.get_json()["data"]
    assert data["token_type"] == "Bearer" and data["user"]["id"] == 1 and data["user"]["username"] == "admin"
    assert "password" not in str(data).lower()
    me = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {data['token']}"})
    assert me.status_code == 200 and me.get_json()["data"]["username"] == "admin"


def test_init_admin_creates_a_user_in_an_empty_database(app, ctx, admin_cfg):
    init_admin(app)
    [admin] = admins()
    assert admin.name == "Admin" and auth.verify_password(admin.password_hash, "1234")
    assert admin.password_hash != "1234"


def test_init_admin_is_idempotent_and_never_overwrites(app, ctx, admin_cfg):
    init_admin(app)
    first = admins()[0].password_hash
    admin_cfg["ADMIN_PASSWORD"] = "a different password"
    out = init_admin(app)
    assert "already exists" in out
    assert len(admins()) == 1 and admins()[0].password_hash == first


def test_init_admin_does_not_take_over_a_user_who_already_has_a_login(app, ctx, admin_cfg):
    db.session.add(User(name="Owner", email="owner@example.com", password_hash=hash_password("owner-pass-1")))
    db.session.add(User(name="No login yet"))
    db.session.commit()
    init_admin(app)
    [admin] = admins()
    assert admin.id == 3  # new account; the two existing users are untouched
    assert auth.verify_password(db.session.get(User, 1).password_hash, "owner-pass-1")
    assert db.session.get(User, 2).password_hash is None


def test_production_needs_an_admin_password_from_the_environment(app, ctx, admin_cfg, monkeypatch):
    monkeypatch.setenv("RENDER", "true")
    out = init_admin(app)
    assert "SKIPPED" in out and admins() == []  # the 1234 development default never applies on Render
    admin_cfg["ADMIN_PASSWORD"] = "1234"
    out = init_admin(app)
    assert "SKIPPED" in out and "1234" not in out and admins() == []
    admin_cfg["ADMIN_PASSWORD"] = "a strong production password"
    init_admin(app)
    assert auth.verify_password(admins()[0].password_hash, "a strong production password")


def test_invalid_username_and_invalid_password_return_401(app, ctx, client, auth_on, admin_cfg):
    init_admin(app)
    bad_user = login(client, username="nobody", password="1234")
    bad_pass = login(client, username="admin", password="12345")
    assert bad_user.status_code == bad_pass.status_code == 401
    assert bad_user.get_json()["error"] == bad_pass.get_json()["error"] == {
        "code": "UNAUTHORIZED", "message": "Invalid username or password."}


def test_username_is_case_insensitive_and_email_login_still_works(app, ctx, client, auth_on, admin_cfg):
    db.session.add(User(name="Owner", email="owner@example.com", password_hash=hash_password("owner-pass-1")))
    db.session.commit()
    init_admin(app)
    assert login(client, username=" ADMIN ", password="1234").status_code == 200
    assert login(client, email="owner@example.com", password="owner-pass-1").status_code == 200
    # the username field also accepts an email address
    assert login(client, username="Owner@Example.com", password="owner-pass-1").status_code == 200


def test_login_requires_a_login_name_and_password(client, auth_on):
    r = login(client, password="1234")
    assert r.status_code == 422 and r.get_json()["error"]["details"]["missing"] == ["username"]
    r = login(client, username="admin")
    assert r.status_code == 422 and r.get_json()["error"]["details"]["missing"] == ["password"]


def test_development_default_never_reaches_a_remote_database(app, ctx, admin_cfg, monkeypatch):
    """A local shell with DATABASE_URL pointing at Render must not get admin / 1234 there."""
    from sqlalchemy.engine import make_url

    from app.extensions import db as _db

    class _Engine:
        url = make_url("postgresql+psycopg2://u@dpg-example.oregon-postgres.render.com/prod")

    monkeypatch.setattr(type(_db), "engine", property(lambda self: _Engine()))
    out = app.test_cli_runner().invoke(args=["auth", "init-admin"]).output
    monkeypatch.undo()
    assert "SKIPPED" in out and admins() == []


def test_existing_admin_without_a_password_gets_one(app, ctx, admin_cfg):
    db.session.add(User(name="Admin row, no password", username="admin"))
    db.session.commit()
    init_admin(app)
    [admin] = admins()
    assert auth.verify_password(admin.password_hash, "1234")


def test_server_start_up_creates_the_admin_and_logs_without_the_password(app, ctx, client, auth_on, admin_cfg,
                                                                           monkeypatch, caplog):
    """Render: gunicorn start-up does the same as `flask auth init-admin`, so login works even when the
    dashboard Start Command does not call init-admin."""
    import logging

    import sys

    from app import _bootstrap_admin

    monkeypatch.setattr(sys, "argv", ["gunicorn", "app:create_app()"])
    # The Alembic run in the session fixture (migrations/env.py fileConfig) disables existing loggers.
    monkeypatch.setattr(logging.getLogger("app"), "disabled", False)  # behave like gunicorn, not the CLI
    monkeypatch.setenv("RENDER", "true")
    admin_cfg["ADMIN_PASSWORD"] = "render admin password 1"
    db.session.add(User(name="Default User"))
    db.session.commit()

    with caplog.at_level(logging.INFO):
        _bootstrap_admin(app)
        _bootstrap_admin(app)  # a restart changes nothing
    db.session.expire_all()
    [admin] = admins()
    assert admin.id == 1
    assert "Admin login assigned" in caplog.text and "Admin login exists" in caplog.text
    assert "render admin password 1" not in caplog.text

    r = login(client, username="admin", password="render admin password 1")
    assert r.status_code == 200
    token = r.get_json()["data"]["token"]
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 200
    assert login(client, username="admin", password="1234").status_code == 401


def test_server_start_up_logs_why_it_skipped(app, ctx, admin_cfg, monkeypatch, caplog):
    import logging

    import sys

    from app import _bootstrap_admin

    monkeypatch.setattr(sys, "argv", ["gunicorn", "app:create_app()"])
    # The Alembic run in the session fixture (migrations/env.py fileConfig) disables existing loggers.
    monkeypatch.setattr(logging.getLogger("app"), "disabled", False)
    monkeypatch.setenv("RENDER", "true")
    with caplog.at_level(logging.INFO):
        _bootstrap_admin(app)
        admin_cfg["ADMIN_PASSWORD"] = "1234"
        _bootstrap_admin(app)
    assert "ADMIN_PASSWORD is not set" in caplog.text
    assert "ADMIN_PASSWORD rejected" in caplog.text and "1234" not in caplog.text
    assert admins() == []


@pytest.mark.parametrize("argv, web", [
    (["gunicorn", "app:create_app()"], True),
    (["flask", "--app", "app", "run", "--port", "5000"], True),
    (["flask.exe", "run"], True),
    (["flask", "--app", "app", "db", "upgrade"], False),
    (["flask", "--app", "app", "auth", "init-admin"], False),
])
def test_admin_setup_runs_only_in_the_web_server(argv, web, monkeypatch):
    import sys

    from app import _is_web_server_process

    monkeypatch.setattr(sys, "argv", argv)
    monkeypatch.delenv("FLASK_RELOAD", raising=False)
    assert _is_web_server_process() is web

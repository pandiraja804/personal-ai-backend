"""Account management CLI (there is deliberately no public sign-up endpoint).

  flask --app app auth set-password --email you@example.com [--user-id 1]
  flask --app app auth create-user --name "Your Name" --email you@example.com
  flask --app app auth init-admin      # default admin login from ADMIN_USERNAME / ADMIN_PASSWORD

Passwords are prompted (hidden, with confirmation); they are never accepted as command-line arguments,
so they do not end up in shell history.
"""
import click
from flask import Flask
from flask.cli import AppGroup
from sqlalchemy import func, select

auth_cli = AppGroup("auth", help="Manage login accounts.")


def _prompt_password() -> str:
    from .utils.auth import validate_new_password
    from .utils.errors import ValidationError

    pw = click.prompt("New password", hide_input=True, confirmation_prompt=True)
    try:
        return validate_new_password(pw)
    except ValidationError as exc:
        raise click.ClickException(exc.message)


@auth_cli.command("set-password")
@click.option("--email", required=True, help="Login email (assigned to the user if it has none).")
@click.option("--user-id", type=int, default=None, help="Existing user id (default: the user with this email).")
def set_password(email: str, user_id: int | None):
    """Set (or reset) a user's password; signs out all existing sessions."""
    from .extensions import db
    from .models import User
    from .utils.auth import hash_password

    email = email.strip().lower()
    by_email = db.session.scalar(select(User).where(func.lower(User.email) == email))
    user = db.session.get(User, user_id) if user_id is not None else by_email
    if user is None:
        raise click.ClickException("User not found. Use --user-id for an existing user, or `auth create-user`.")
    if by_email is not None and by_email.id != user.id:
        raise click.ClickException("That email already belongs to another user.")
    user.email = email
    user.password_hash = hash_password(_prompt_password())
    user.token_version += 1
    db.session.commit()
    click.echo(f"Password set for user {user.id} ({email}).")


@auth_cli.command("create-user")
@click.option("--name", required=True)
@click.option("--email", required=True)
def create_user(name: str, email: str):
    """Create a new user with a password."""
    from .extensions import db
    from .models import User
    from .utils.auth import hash_password

    email = email.strip().lower()
    if db.session.scalar(select(User.id).where(func.lower(User.email) == email)) is not None:
        raise click.ClickException("A user with that email already exists.")
    user = User(name=name.strip(), email=email, password_hash=hash_password(_prompt_password()))
    db.session.add(user)
    db.session.commit()
    click.echo(f"Created user {user.id} ({email}).")


USERNAME_RE = r"[a-z0-9][a-z0-9._-]{1,63}"


@auth_cli.command("init-admin")
def init_admin():
    """Create the default admin login (ADMIN_USERNAME / ADMIN_PASSWORD) only if it does not exist.

    Idempotent and safe to run on every deploy:
      - a user with that username already exists -> nothing changes (credentials are never overwritten);
      - no account can log in yet -> the login is attached to the oldest active user without one
        (user 1 in a single-user install), so the admin sees the existing schedules, chats and memories;
      - otherwise a new user is created.
    The password comes from ADMIN_PASSWORD (development falls back to the local default, never on
    Render), is stored only as a hash, and is never printed. Problems are reported as SKIPPED with
    exit code 0 so a missing variable never stops the web server from starting.
    """
    import os
    import re

    from flask import current_app
    from sqlalchemy.exc import IntegrityError

    from .extensions import db
    from .models import User
    from .utils.auth import hash_password, validate_new_password
    from .utils.errors import ValidationError

    cfg = current_app.config
    username = (cfg.get("ADMIN_USERNAME") or "admin").strip().lower()
    if not re.fullmatch(USERNAME_RE, username):
        click.echo("init-admin SKIPPED: ADMIN_USERNAME must be 2-64 characters: a-z, 0-9, '.', '_' or '-'.")
        return

    existing = db.session.scalar(select(User).where(func.lower(User.username) == username))
    if existing is not None:
        click.echo(f"init-admin: user '{username}' already exists (id {existing.id}); credentials unchanged.")
        return

    on_render = bool(os.getenv("RENDER"))
    # The development default may only ever reach a database on this machine: never Render's, even
    # when DATABASE_URL points there from a local shell.
    local_db = (db.engine.url.host or "localhost") in ("localhost", "127.0.0.1", "::1")
    password, source = cfg.get("ADMIN_PASSWORD"), "ADMIN_PASSWORD"
    if not password and cfg.get("DEFAULT_ADMIN_PASSWORD") and not on_render and local_db:
        password, source = cfg["DEFAULT_ADMIN_PASSWORD"], "the development default"
    if not password:
        click.echo("init-admin SKIPPED: ADMIN_PASSWORD is not set, so no admin login was created.")
        return
    if source == "ADMIN_PASSWORD" and (on_render or not local_db or not cfg.get("DEBUG")):
        try:
            validate_new_password(password)  # production: same policy as change-password (>= 8 chars)
        except ValidationError as exc:
            click.echo(f"init-admin SKIPPED: ADMIN_PASSWORD rejected: {exc.message}")
            return

    any_login = db.session.scalar(select(User.id).where(User.password_hash.is_not(None)).limit(1))
    target = None
    if any_login is None:
        target = db.session.scalar(
            select(User).where(User.username.is_(None), User.password_hash.is_(None), User.is_active.is_(True))
            .order_by(User.id).limit(1)
        )
    if target is not None:
        target.username = username
        target.password_hash = hash_password(password)
        action = f"assigned to existing user {target.id} ({target.name})"
    else:
        target = User(name=cfg.get("ADMIN_NAME") or "Admin", username=username, password_hash=hash_password(password))
        db.session.add(target)
        action = "created as a new user"
    try:
        db.session.commit()
    except IntegrityError:  # another process created it at the same moment
        db.session.rollback()
        click.echo(f"init-admin: user '{username}' already exists; credentials unchanged.")
        return
    click.echo(f"init-admin: login '{username}' {action} (id {target.id}), password from {source}.")


def register_commands(app: Flask) -> None:
    app.cli.add_command(auth_cli)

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


@auth_cli.command("init-admin")
def init_admin():
    """Create the default admin login (ADMIN_USERNAME / ADMIN_PASSWORD) only if it does not exist.

    Idempotent and safe on every deploy; never overwrites an existing password, never prints it.
    Problems are reported as SKIPPED with exit code 0 so a missing variable never stops the web server
    from starting. Rules: app/services/admin_bootstrap.py (the server also runs it at start-up).
    """
    from .services.admin_bootstrap import ensure_admin

    status, message = ensure_admin()
    click.echo(f"init-admin{' SKIPPED' if status == 'skipped' else ''}: {message}")


def register_commands(app: Flask) -> None:
    app.cli.add_command(auth_cli)

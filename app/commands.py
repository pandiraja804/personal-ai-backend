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


ai_cli = AppGroup("ai", help="Check the AI provider configuration.")


@ai_cli.command("check")
@click.option("--model", default=None, help="Gemini model to verify (default: GEMINI_MODEL).")
@click.option("--list/--no-list", "show_list", default=True, help="List the Gemini models this key can use.")
def ai_check(model: str | None, show_list: bool):
    """Verify the configured provider: models available to the key, and one real test request.

    Never prints the API key. Exit code 1 when the provider cannot answer."""
    from flask import current_app

    from .services import ai_service
    from .utils.errors import AIServiceError

    cfg = current_app.config
    name = ai_service.provider_name(cfg)
    click.echo(f"AI provider: {name}")
    if name == "gemini":
        if not cfg.get("GEMINI_API_KEY"):
            raise click.ClickException("GEMINI_API_KEY is not set.")
        model = model or cfg.get("GEMINI_MODEL")
        lister = ai_service.GeminiService(cfg["GEMINI_API_KEY"], model or "unset", cfg.get("GEMINI_TIMEOUT_SECONDS", 25))
        try:
            models = lister.available_models()
        except Exception as exc:  # report the error class only (messages may echo request details)
            raise click.ClickException(f"Could not list Gemini models: {exc.__class__.__name__}: "
                                       f"{getattr(exc, 'status', '') or ''} {getattr(exc, 'code', '') or ''}".strip())
        names = {m["name"] for m in models}
        if show_list:
            click.echo(f"{len(models)} models support generateContent for this key:")
            for m in sorted(models, key=lambda x: x["name"]):
                click.echo(f"  {m['name']:<45} in={m['input_token_limit']} out={m['output_token_limit']} "
                           f"thinking={m['thinking']}")
        if not model:
            raise click.ClickException("GEMINI_MODEL is not set. Pick one of the models above.")
        if model not in names:
            raise click.ClickException(f"Model '{model}' is not available to this key.")
        click.echo(f"Model '{model}' is available.")
        svc = ai_service.GeminiService(cfg["GEMINI_API_KEY"], model, cfg.get("GEMINI_TIMEOUT_SECONDS", 25))
    else:
        svc = ai_service.build_ai(cfg)
    try:
        text = svc.chat_text("Reply with exactly: OK", [{"role": "user", "content": "Health check"}],
                             temperature=0, max_tokens=50)
        data = svc.chat_json("Return a JSON object with key ok set to true.", [{"role": "user", "content": "check"}],
                             schema_hint='{"ok": true}', max_tokens=100)
    except AIServiceError as exc:
        raise click.ClickException(f"Test request failed: {(exc.details or {}).get('reason', exc.code)}: {exc.message}")
    click.echo(f"Text reply: {text[:80]!r}")
    click.echo(f"JSON reply: {data}")
    click.echo("AI provider OK.")


english_cli = AppGroup("english", help="English Learning Assistant content (shared word list).")


def _echo_import(report, report_path: str | None) -> None:
    from .services.english_import_service import write_rejected_csv

    d = report.to_dict()
    click.echo(("DRY RUN (nothing written): " if report.dry_run else "") +
               f"{d['total']} rows: {d['inserted']} new, {d['updated']} updated, {d['unchanged']} unchanged, "
               f"{d['skipped_existing']} existing skipped, {d['rejected']} rejected.")
    if report.rejected:
        if report_path:
            write_rejected_csv(report, report_path)
            click.echo(f"Rejected rows written to {report_path}")
        for r in report.rejected[:20]:
            click.echo(f"  row {r['row']} ({r['word']}): {r['errors']}")
        if len(report.rejected) > 20:
            click.echo(f"  ... and {len(report.rejected) - 20} more" + ("" if report_path else
                                                                        " (use --report FILE to save all)"))


@english_cli.command("import-vocab")
@click.argument("path", type=click.Path(exists=True, dir_okay=False))
@click.option("--dry-run", is_flag=True, help="Validate and count only; write nothing.")
@click.option("--update/--no-update", "update_existing", default=True,
              help="Update words that already exist (default) or leave them unchanged.")
@click.option("--source", type=click.Choice(["import", "curated", "generated", "ai"]), default="import")
@click.option("--unreviewed", is_flag=True, help="Mark imported words as not yet reviewed.")
@click.option("--report", "report_path", type=click.Path(dir_okay=False), default=None,
              help="Write rejected rows (row, word, errors) to this CSV file.")
def import_vocab(path, dry_run, update_existing, source, unreviewed, report_path):
    """Import words from a CSV or JSON file. Safe to run again: no duplicates are created."""
    from .services.english_import_service import RowError, import_rows, read_file

    try:
        rows = read_file(path)
    except (RowError, ValueError) as exc:
        raise click.ClickException(f"Could not read {path}: {exc}")
    report = import_rows(rows, dry_run=dry_run, update_existing=update_existing, source=source,
                         reviewed=not unreviewed)
    _echo_import(report, report_path)


@english_cli.command("seed-vocab")
@click.option("--dry-run", is_flag=True, help="Validate and count only; write nothing.")
def seed_vocab(dry_run):
    """Load the curated starter word list (app/data/english/vocabulary). Safe to run again."""
    from .services.english_import_service import import_rows, starter_rows

    # Curated by the developers but not yet checked by a Tamil reviewer: marked unreviewed until approved.
    report = import_rows(starter_rows(), dry_run=dry_run, source="curated", reviewed=False)
    _echo_import(report, None)


def register_commands(app: Flask) -> None:
    app.cli.add_command(auth_cli)
    app.cli.add_command(ai_cli)
    app.cli.add_command(english_cli)

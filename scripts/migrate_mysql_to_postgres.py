"""Copy existing data from the local MySQL database into the (empty) Render PostgreSQL database.

Why not import the mysqldump file? A MySQL dump uses MySQL-only syntax (backticks, ENGINE=InnoDB,
tinyint(1) booleans, backslash string escapes) that PostgreSQL rejects. Instead:

  1. The PostgreSQL schema is created by the app's own Alembic migration (`flask db upgrade`),
     so it is identical to what the models expect.
  2. This script reads every table from MySQL through the app's SQLAlchemy models and inserts
     the rows into PostgreSQL, letting SQLAlchemy convert types (tinyint -> boolean, JSON, datetimes).
     Primary keys are copied as-is, so every relationship (foreign key) is preserved.
  3. PostgreSQL id sequences are advanced past the copied ids so new rows do not collide.

Safety:
  - MySQL is only read (SELECT). Nothing in the local database is changed.
  - The target must already have the schema at the same Alembic revision as the source.
  - It refuses to run if any target table already contains rows (it never deletes or overwrites).
  - Everything runs in ONE transaction on the target: on any error nothing is kept.
  - Without --execute it is a dry run that only reports row counts.

Usage (PowerShell, from the backend folder):
  $env:TARGET_DATABASE_URL = "<Render PostgreSQL *External* Database URL>"
  venv\\Scripts\\python scripts\\migrate_mysql_to_postgres.py            # dry run
  venv\\Scripts\\python scripts\\migrate_mysql_to_postgres.py --execute  # copy
  Remove-Item Env:TARGET_DATABASE_URL

The source is the local MySQL database from .env (DATABASE_HOST/PORT/NAME/USER/PASSWORD), or
SOURCE_DATABASE_URL if set. URLs are read from environment variables so passwords never appear
in the command line, and they are never printed.
"""
import argparse
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ["SCHEDULER_ENABLED"] = "false"

from sqlalchemy import JSON, Integer, MetaData, create_engine, func, select, text  # noqa: E402
from sqlalchemy.engine import make_url  # noqa: E402

BATCH = 500


def _normalize(url: str) -> str:
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    if url.startswith("postgresql://"):
        url = "postgresql+psycopg2://" + url[len("postgresql://"):]
    return url


def _describe(engine) -> str:
    u = engine.url
    return f"{u.drivername} host={u.host or '-'} db={u.database or '-'}"


def _app_tables():
    from app import models  # noqa: F401  (registers every model on db.metadata)
    from app.extensions import db

    return list(db.metadata.sorted_tables)  # parents before children (FK order)


def _revision(conn) -> str | None:
    try:
        return conn.execute(text("SELECT version_num FROM alembic_version")).scalar()
    except Exception:
        return None


def copy_all(source, target, execute: bool) -> dict[str, int]:
    tables = _app_tables()
    with source.connect() as src, target.connect() as dst:
        src_rev, dst_rev = _revision(src), _revision(dst)
        if dst_rev is None:
            raise SystemExit("Target has no schema. Create it first with `flask db upgrade` (see docs).")
        if src_rev != dst_rev:
            raise SystemExit(f"Schema revision mismatch: source={src_rev} target={dst_rev}. Upgrade both first.")

        non_empty = [t.name for t in tables if dst.execute(select(func.count()).select_from(t)).scalar()]
        if non_empty:
            raise SystemExit(f"Refusing to copy: target tables already contain data: {', '.join(non_empty)}")

        counts = {t.name: src.execute(select(func.count()).select_from(t)).scalar() for t in tables}
        for name, n in counts.items():
            print(f"  {name:<22} {n:>7} rows")
        if not execute:
            print("Dry run only. Re-run with --execute to copy.")
            return counts

        # Insert through copies of the tables whose JSON columns store Python None as SQL NULL,
        # exactly as MySQL had it (the default would write the JSON literal 'null').
        insert_md = MetaData()
        dst.rollback()  # end the read-only checks' implicit transaction; the copy gets its own
        with dst.begin():
            for table in tables:
                tgt = table.to_metadata(insert_md)
                for col in tgt.columns:
                    if isinstance(col.type, JSON):
                        col.type = JSON(none_as_null=True)
                cols = list(table.columns)
                result = src.execution_options(stream_results=True).execute(select(table).order_by(*table.primary_key.columns))
                while rows := result.fetchmany(BATCH):
                    dst.execute(tgt.insert(), [{c.key: r._mapping[c] for c in cols} for r in rows])

                pks = list(table.primary_key.columns)
                if target.dialect.name == "postgresql" and len(pks) == 1 and isinstance(pks[0].type, Integer):
                    # Advance the SERIAL sequence past the copied ids (no-op for non-serial keys).
                    for pk in pks:
                        dst.execute(text(
                                f"SELECT setval(pg_get_serial_sequence(:t, :c), COALESCE(MAX({pk.name}), 1), "
                                f"MAX({pk.name}) IS NOT NULL) FROM {table.name}"), {"t": table.name, "c": pk.name})

            copied = {t.name: dst.execute(select(func.count()).select_from(t)).scalar() for t in tables}
            if copied != counts:
                raise RuntimeError(f"Row counts differ after copy, rolling back. source={counts} target={copied}")
        print("Copied all tables; row counts verified; id sequences reset.")
        return copied


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--execute", action="store_true", help="actually copy (default: dry run)")
    args = parser.parse_args()

    target_url = os.getenv("TARGET_DATABASE_URL")
    if not target_url:
        raise SystemExit("Set TARGET_DATABASE_URL to the Render PostgreSQL External Database URL.")
    target_url = _normalize(target_url)
    if not make_url(target_url).drivername.startswith("postgresql"):
        raise SystemExit("TARGET_DATABASE_URL must be a PostgreSQL URL.")

    from app.config.settings import _env, build_database_uri

    # Passing the database name explicitly skips DATABASE_URL, so this is always the local MySQL source.
    source_url = os.getenv("SOURCE_DATABASE_URL") or build_database_uri(_env("DATABASE_NAME", "personal_ai_assistant"))

    source, target = create_engine(source_url), create_engine(target_url, pool_pre_ping=True)
    print(f"Source: {_describe(source)}\nTarget: {_describe(target)}")
    copy_all(source, target, args.execute)


if __name__ == "__main__":
    main()

"""Get the database ready: create it if it's missing, then run any pending migrations.

The API does this automatically when it starts (see ocmer/api/app.py).
To do it by hand, from backend/:  uv run python -m ocmer.db.setup
"""

import sys

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from ocmer.config import settings
from ocmer.db.migrate import run_migrations


def with_timeout(database_url: str) -> str:
    """Add the connect timeout from settings, unless the URL already sets its own."""
    if "connect_timeout" in conninfo_to_dict(database_url):
        return database_url
    return make_conninfo(database_url, connect_timeout=settings.database_connect_timeout_seconds)


def create_database(database_url: str) -> bool:
    """Create the database named in the URL if it doesn't exist. Returns True if it was created."""
    db_name = conninfo_to_dict(database_url)["dbname"]
    # CREATE DATABASE has to be run from a different database, so connect to the
    # built-in "postgres" one. It also can't run inside a transaction, hence autocommit.
    maintenance_url = make_conninfo(with_timeout(database_url), dbname="postgres")
    with psycopg.connect(maintenance_url, autocommit=True) as conn:
        exists = conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (db_name,)).fetchone()
        if exists:
            return False
        try:
            conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(db_name)))
        except psycopg.errors.DuplicateDatabase:
            # Another copy of the app created it a moment ago. That's fine.
            return False
        return True


def prepare_database(database_url: str) -> tuple[bool, list[str]]:
    """Create the database if needed and apply pending migrations.

    Returns whether the database was created and which migration files ran.
    """
    created = create_database(database_url)
    with psycopg.connect(with_timeout(database_url)) as conn:
        applied = run_migrations(conn)
    return created, applied


def main() -> None:
    db_name = conninfo_to_dict(settings.database_url)["dbname"]
    try:
        created, applied = prepare_database(settings.database_url)
    except psycopg.OperationalError as exc:
        sys.exit(f"Could not connect to PostgreSQL: {exc}")
    print(f"{'Created' if created else 'Found'} database {db_name!r}.")
    print(f"Applied: {', '.join(applied)}" if applied else "Already up to date.")


if __name__ == "__main__":
    main()

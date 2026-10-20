"""Runs the numbered SQL files in ocmer/db/migrations/ that haven't been applied yet.

Each file is named like 0003_add_something.sql. Files run in number order, and the
ocmer.schema_migrations table records which ones are done, so each runs only once.
To change the database, add a new file with the next number. Don't edit old ones.
"""

import re
from pathlib import Path

import psycopg

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"
MIGRATION_NAME = re.compile(r"^(\d{4})_[a-z0-9_]+\.sql$")

# Any fixed number works here, as long as nothing else uses it. It makes sure two
# copies of the app starting at the same time don't both run the migrations.
MIGRATION_LOCK_ID = 7_352_001


def find_migrations() -> list[tuple[str, Path]]:
    """Return (version, path) for every migration file, sorted by version."""
    found = []

    for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
        match = MIGRATION_NAME.match(path.name)
        if match is None:
            raise ValueError(f"Migration file {path.name} should be named like 0001_short_name.sql")
        found.append((match.group(1), path))

    versions = [version for version, _ in found]

    if len(versions) != len(set(versions)):
        raise ValueError(f"Two migration files share a number in {MIGRATIONS_DIR}")
    
    return found


def run_migrations(conn: psycopg.Connection) -> list[str]:
    """Apply any migrations not yet recorded and return the file names that ran."""
    applied_now = []
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (MIGRATION_LOCK_ID,))
        conn.execute("CREATE SCHEMA IF NOT EXISTS ocmer")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS ocmer.schema_migrations (
                version varchar(4) PRIMARY KEY,
                name text NOT NULL,
                applied_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        done = {row[0] for row in conn.execute("SELECT version FROM ocmer.schema_migrations")}

        for version, path in find_migrations():
            if version in done:
                continue
            # Each file gets its own savepoint, so if one fails, the error says which
            # file it was and none of the pending migrations are kept.
            with conn.transaction():
                try:
                    conn.execute(path.read_text(encoding="utf-8"))

                except psycopg.Error as exc:
                    raise RuntimeError(f"Migration {path.name} failed: {exc}") from exc
                
                conn.execute(
                    "INSERT INTO ocmer.schema_migrations (version, name) VALUES (%s, %s)",
                    (version, path.name),
                )
            applied_now.append(path.name)
            
    return applied_now

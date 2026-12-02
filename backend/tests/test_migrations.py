"""Automatic database setup: migrations run on an empty database, once each.

Needs a running PostgreSQL (see README). Skipped if it can't connect.
"""

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg.conninfo import conninfo_to_dict

from conftest import MAINTENANCE_URL
from ocmer.api import app as app_module
from ocmer.db import migrate
from ocmer.db.setup import prepare_database, with_timeout
from ocmer.services.target_types import TARGET_TYPES

# The real migration files, so adding one doesn't mean updating every test below.
ALL_FILES = [path.name for _, path in migrate.find_migrations()]
ALL_VERSIONS = [version for version, _ in migrate.find_migrations()]
# The number a teammate's next migration would get.
NEXT_VERSION = f"{int(ALL_VERSIONS[-1]) + 1:04d}"


def table_names(url):
    with psycopg.connect(url) as conn:
        return {row[0] for row in conn.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema = 'ocmer'"
        )}


def applied_versions(url):
    with psycopg.connect(url) as conn:
        return [row[0] for row in conn.execute("SELECT version FROM ocmer.schema_migrations ORDER BY version")]


def test_migration_files_are_numbered_in_order():
    versions = [version for version, _ in migrate.find_migrations()]
    assert versions == sorted(versions)
    assert versions[:3] == ["0001", "0002", "0003"]


def test_empty_database_gets_every_table(empty_database_url):
    created, applied = prepare_database(empty_database_url)
    assert created
    assert applied == ALL_FILES
    assert {"test_plans", "scenario_executions", "schema_migrations"} <= table_names(empty_database_url)
    assert len(table_names(empty_database_url)) == 18


def test_migrations_only_run_once(empty_database_url):
    prepare_database(empty_database_url)
    created, applied = prepare_database(empty_database_url)
    assert (created, applied) == (False, [])
    assert applied_versions(empty_database_url) == ALL_VERSIONS
    # The seed migrations didn't add a template twice: one row per target type (1.8.1).
    with psycopg.connect(empty_database_url) as conn:
        assert conn.execute("SELECT count(*) FROM ocmer.target_templates").fetchone()[0] == len(TARGET_TYPES)


def test_only_new_migrations_run(empty_database_url, tmp_path, monkeypatch):
    prepare_database(empty_database_url)
    # Pretend a teammate added the next migration after this database was set up.
    for _, path in migrate.find_migrations():
        (tmp_path / path.name).write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
    (tmp_path / f"{NEXT_VERSION}_add_example_column.sql").write_text(
        "ALTER TABLE ocmer.test_plans ADD COLUMN example_note text;", encoding="utf-8"
    )
    monkeypatch.setattr(migrate, "MIGRATIONS_DIR", tmp_path)

    _, applied = prepare_database(empty_database_url)
    assert applied == [f"{NEXT_VERSION}_add_example_column.sql"]
    assert applied_versions(empty_database_url) == ALL_VERSIONS + [NEXT_VERSION]


def test_a_failing_migration_is_not_recorded(empty_database_url, tmp_path, monkeypatch):
    prepare_database(empty_database_url)
    for _, path in migrate.find_migrations():
        (tmp_path / path.name).write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
    (tmp_path / f"{NEXT_VERSION}_broken.sql").write_text(
        "ALTER TABLE ocmer.no_such_table ADD COLUMN x text;", encoding="utf-8"
    )
    monkeypatch.setattr(migrate, "MIGRATIONS_DIR", tmp_path)

    with pytest.raises(RuntimeError, match=f"{NEXT_VERSION}_broken.sql"):
        prepare_database(empty_database_url)
    # The broken migration wasn't marked as done, so it will be tried again once it's fixed.
    assert applied_versions(empty_database_url) == ALL_VERSIONS


def test_badly_named_migration_file_is_reported(tmp_path, monkeypatch):
    (tmp_path / "add_column.sql").write_text("SELECT 1;", encoding="utf-8")
    monkeypatch.setattr(migrate, "MIGRATIONS_DIR", tmp_path)
    with pytest.raises(ValueError, match="add_column.sql"):
        migrate.find_migrations()


def test_app_startup_builds_the_empty_database(empty_database_url, monkeypatch):
    monkeypatch.setattr(app_module.settings, "database_url", empty_database_url)
    monkeypatch.setattr(app_module.settings, "migrate_on_startup", True)
    # Entering the TestClient runs the app's startup code, just like uvicorn does.
    with TestClient(app_module.app) as client:
        assert client.get("/openapi.json").status_code == 200
    assert "test_plans" in table_names(empty_database_url)
    assert applied_versions(empty_database_url) == ALL_VERSIONS


def test_app_startup_fails_fast_when_postgres_is_down(monkeypatch):
    # Nothing listens on port 1, so the connection is refused straight away.
    # The timeout is set here too: some firewalls drop the packets instead of
    # refusing them, which would otherwise hang this test for minutes.
    monkeypatch.setattr(
        app_module.settings,
        "database_url",
        "postgresql://postgres@127.0.0.1:1/ocmer?connect_timeout=5",
    )
    monkeypatch.setattr(app_module.settings, "migrate_on_startup", True)
    with pytest.raises(psycopg.OperationalError):
        with TestClient(app_module.app):
            pass


def test_timeout_is_added_unless_the_url_sets_one():
    assert conninfo_to_dict(with_timeout("postgresql://u@h/db"))["connect_timeout"] == "5"
    assert conninfo_to_dict(with_timeout("postgresql://u@h/db?connect_timeout=30"))["connect_timeout"] == "30"


def test_app_startup_can_be_turned_off(empty_database_url, monkeypatch):
    monkeypatch.setattr(app_module.settings, "database_url", empty_database_url)
    monkeypatch.setattr(app_module.settings, "migrate_on_startup", False)
    with TestClient(app_module.app):
        pass
    # Nothing was created, not even the database.
    name = conninfo_to_dict(empty_database_url)["dbname"]
    with psycopg.connect(MAINTENANCE_URL) as conn:
        assert conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone() is None

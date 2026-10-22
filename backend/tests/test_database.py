import json
from pathlib import Path

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import make_conninfo

from ocmer.config import settings
from ocmer.db.setup import prepare_database, with_timeout

EXAMPLE_PATH = Path(__file__).resolve().parents[2] / "data" / "scenario.example.json"
MAINTENANCE_URL = make_conninfo(with_timeout(settings.database_url), dbname="postgres")


def drop_database(name):
    with psycopg.connect(MAINTENANCE_URL, autocommit=True) as conn:
        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name)))


@pytest.fixture(scope="session")
def postgres_available():
    """Skip database tests when PostgreSQL isn't running, instead of failing them."""
    try:
        psycopg.connect(MAINTENANCE_URL).close()
    except psycopg.OperationalError as exc:
        pytest.skip(f"PostgreSQL is not reachable: {exc}")


@pytest.fixture
def empty_database_url(postgres_available, request):
    """The URL of a database that doesn't exist yet. It's dropped again after the test."""
    name = f"ocmer_test_{request.node.name[:30].lower()}"
    drop_database(name)
    yield make_conninfo(settings.database_url, dbname=name)
    drop_database(name)


@pytest.fixture(scope="session")
def database_url(postgres_available):
    """A fresh ocmer_test database built by the migrations, shared by the whole test run."""
    # Tests use their own database so they never touch your real "ocmer" data.
    drop_database("ocmer_test")
    url = make_conninfo(settings.database_url, dbname="ocmer_test")
    prepare_database(url)
    yield url
    drop_database("ocmer_test")


@pytest.fixture
def conn(database_url):
    """A connection where everything is rolled back after the test, so tests don't affect each other."""
    # The first query opens a transaction. After that, any conn.transaction() in the
    # code becomes a savepoint inside it, so this rollback undoes everything the test wrote.
    with psycopg.connect(database_url) as connection:
        connection.execute("SELECT 1")
        yield connection
        connection.rollback()


def rejects(conn, sql, params=(), error=psycopg.errors.IntegrityError):
    """Assert the statement fails, then undo just that statement so the test can keep going."""
    with pytest.raises(error):
        with conn.transaction():
            conn.execute(sql, params)


@pytest.fixture
def example_data():
    return json.loads(EXAMPLE_PATH.read_text(encoding="utf-8"))

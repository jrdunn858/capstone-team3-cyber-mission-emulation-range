import json
from pathlib import Path

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import make_conninfo

from ocmer.config import settings
from ocmer.db.setup import prepare_database, with_timeout

MAINTENANCE_URL = make_conninfo(with_timeout(settings.database_url), dbname='postgres')
EXAMPLE_PATH = Path(__file__).resolve().parents[2] / 'data' / 'scenario.example.json'
# Tests only ever create and drop databases whose names start with this, so they
# can't touch the real "ocmer" database.
TEST_DATABASE_PREFIX = 'ocmer_test'


def drop_database(name):
    if not name.startswith(TEST_DATABASE_PREFIX):
        raise ValueError(f'Tests may only drop {TEST_DATABASE_PREFIX}* databases, not {name!r}')
    with psycopg.connect(MAINTENANCE_URL, autocommit=True) as conn:
        conn.execute(sql.SQL('DROP DATABASE IF EXISTS {} WITH (FORCE)').format(sql.Identifier(name)))


@pytest.fixture(scope='session')
def postgres_available():
    """Skip the database tests when PostgreSQL isn't running, instead of failing them."""
    try:
        psycopg.connect(MAINTENANCE_URL).close()
    except psycopg.Error as exc:
        pytest.skip(f'PostgreSQL is not reachable: {exc}')


@pytest.fixture(autouse=True)
def no_database_on_app_startup(monkeypatch):
    """Starting the app in a test doesn't create or migrate the real database.

    Tests that check the startup step turn it back on themselves.
    """
    monkeypatch.setattr(settings, 'migrate_on_startup', False)


@pytest.fixture
def empty_database_url(postgres_available, request):
    """The URL of a database that doesn't exist yet. It's dropped again after the test."""
    name = f'{TEST_DATABASE_PREFIX}_{request.node.name[:30].lower()}'
    drop_database(name)
    yield make_conninfo(settings.database_url, dbname=name)
    drop_database(name)


@pytest.fixture(scope='session')
def database_url(postgres_available):
    """A fresh ocmer_test database built by the migrations, shared by the whole test run."""
    drop_database(TEST_DATABASE_PREFIX)
    url = make_conninfo(settings.database_url, dbname=TEST_DATABASE_PREFIX)
    prepare_database(url)
    yield url
    drop_database(TEST_DATABASE_PREFIX)


@pytest.fixture
def conn(database_url):
    """A connection where everything is rolled back after the test, so tests don't affect each other."""
    # The first query opens a transaction. After that, any conn.transaction() in the
    # code becomes a savepoint inside it, so this rollback undoes everything the test wrote.
    with psycopg.connect(database_url) as connection:
        connection.execute('SELECT 1')
        yield connection
        connection.rollback()


def rejects(conn, sql, params=(), error=psycopg.errors.IntegrityError):
    """Assert the statement fails, then undo just that statement so the test can keep going."""
    with pytest.raises(error):
        with conn.transaction():
            conn.execute(sql, params)


@pytest.fixture
def example_data():
    return json.loads(EXAMPLE_PATH.read_text(encoding='utf-8'))


@pytest.fixture
def api_client(conn):
    """A test client for the API that uses this test's own database connection.

    The connection's transaction is rolled back after the test, so the request sees the runs a test
    creates and none of them are saved. The client isn't entered as a context manager, so the
    app's startup step doesn't run.
    """
    from fastapi.testclient import TestClient

    from ocmer.api.app import app
    from ocmer.api.deps import get_conn

    app.dependency_overrides[get_conn] = lambda: conn
    yield TestClient(app)
    app.dependency_overrides.pop(get_conn, None)

import json
from pathlib import Path

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from ocmer.config import settings
from ocmer.db.setup import prepare_database, with_timeout

MAINTENANCE_URL = make_conninfo(with_timeout(settings.database_url), dbname='postgres')
EXAMPLE_PATH = Path(__file__).resolve().parents[2] / 'data' / 'scenario.example.json'


def drop_database(name):
    with psycopg.connect(MAINTENANCE_URL, autocommit=True) as conn:
        conn.execute(sql.SQL('DROP DATABASE IF EXISTS {} WITH (FORCE)').format(sql.Identifier(name)))


@pytest.fixture(scope='session')
def postgres_available():
    try:
        with psycopg.connect(MAINTENANCE_URL) as conn:
            conn.execute('SELECT 1')
        return True
    except psycopg.Error:
        return False


@pytest.fixture
def empty_database_url(postgres_available, request):
    """The URL of the `ocmer` database, dropped before and after each test.

    PostgreSQL is skipped when it isn't running. The fixture starts each test
    from a clean slate: `ocmer` is dropped first, so tests that need a database
    create it themselves with `prepare_database()`. It's dropped again on
    teardown so tests never share state.
    """
    if not postgres_available:
        request.skip_test('PostgreSQL is not running; skipping database tests')
    name = conninfo_to_dict(settings.database_url)['dbname']
    drop_database(name)
    yield make_conninfo(settings.database_url, dbname=name)
    drop_database(name)


@pytest.fixture(scope='session')
def database_url(postgres_available, request):
    if not postgres_available:
        request.skip_test('PostgreSQL is not running; skipping database tests')
    url = settings.database_url
    prepare_database(url)
    yield url
    # Nothing to clean up on the real database.


@pytest.fixture
def conn(database_url):
    with psycopg.connect(database_url) as connection:
        connection.execute('SELECT 1')
        yield connection
        connection.rollback()


def rejects(conn, sql, params=(), error=psycopg.errors.IntegrityError):
    with pytest.raises(error):
        with conn.transaction():
            conn.execute(sql, params)


@pytest.fixture
def example_data():
    return json.loads(EXAMPLE_PATH.read_text(encoding='utf-8'))

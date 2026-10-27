"""Dependencies shared by the API's endpoints."""

from collections.abc import Iterator

import psycopg

from ocmer.config import settings
from ocmer.db.setup import with_timeout


def get_conn() -> Iterator[psycopg.Connection]:
    """A PostgreSQL connection for one request, closed when the request ends.

    If the database can't be reached, psycopg.OperationalError is raised and the app answers 503
    (see ocmer.api.app). Tests replace this dependency with their own connection.
    """
    with psycopg.connect(with_timeout(settings.database_url)) as conn:
        yield conn

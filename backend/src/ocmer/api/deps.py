"""Dependencies shared by the API's endpoints."""

from collections.abc import Callable, Iterator

import psycopg

from ocmer.config import settings
from ocmer.db.setup import with_timeout
from ocmer.services.kill_switch import Cleanup, tear_down_run
from ocmer.services.range_lifecycle import DockerComposeRangeLifecycle


def get_conn() -> Iterator[psycopg.Connection]:
    """A PostgreSQL connection for one request, closed when the request ends.

    If the database can't be reached, psycopg.OperationalError is raised and the app answers 503
    (see ocmer.api.app). Tests replace this dependency with their own connection.
    """
    with psycopg.connect(with_timeout(settings.database_url)) as conn:
        yield conn


def get_tear_down() -> Callable[[str], Cleanup]:
    """The step that stops a killed run's environment (see ocmer.services.kill_switch).

    Tests replace it, so they never touch Docker.
    """
    return tear_down_run


def get_lifecycle() -> DockerComposeRangeLifecycle:
    """The range lifecycle (1.2), for the endpoints that read ranges.

    If the backend was started without the repository's files, RangeOperationError is raised and the
    app answers 502 (see ocmer.api.app). Tests replace this dependency, so they never touch Docker.
    """
    return DockerComposeRangeLifecycle()

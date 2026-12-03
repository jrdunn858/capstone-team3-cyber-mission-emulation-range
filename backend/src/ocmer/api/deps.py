"""Dependencies shared by the API's endpoints."""

import threading
from collections.abc import Callable, Iterator

import psycopg

from ocmer.api.schemas.scenarios import Scenario
from ocmer.config import settings
from ocmer.db.runs import TestPlan
from ocmer.db.setup import with_timeout
from ocmer.services.kill_switch import Cleanup, tear_down_run
from ocmer.services.range_lifecycle import DockerComposeRangeLifecycle
from ocmer.services.run_pipeline import start_pipeline, start_pipelines_in_turn
from ocmer.services.scenario_trial import Trial, try_scenario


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


def get_start_pipeline() -> Callable[[TestPlan], threading.Thread]:
    """The step that carries a new run out in the background (see ocmer.services.run_pipeline).

    Tests replace it, so they never touch Docker or start a thread.
    """
    return start_pipeline


def get_start_pipelines_in_turn() -> Callable[[list[TestPlan]], threading.Thread]:
    """The step that carries several new runs out one after another in the background (5.8.4).

    Tests replace it, so they never touch Docker or start a thread.
    """
    return start_pipelines_in_turn


def get_try_scenario() -> Callable[[Scenario], Trial]:
    """The step that tries a draft on a temporary range (see ocmer.services.scenario_trial, 3.7).

    Tests replace it, so they never touch Docker.
    """
    return try_scenario


def get_lifecycle() -> DockerComposeRangeLifecycle:
    """The range lifecycle (1.2), for the endpoints that read ranges.

    If the backend was started without the repository's files, RangeOperationError is raised and the
    app answers 502 (see ocmer.api.app). Tests replace this dependency, so they never touch Docker.
    """
    return DockerComposeRangeLifecycle()

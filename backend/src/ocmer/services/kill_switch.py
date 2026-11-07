"""Stopping a run's environment when an operator kills the run (5.4.1).

POST /api/runs/{run_id}/kill calls tear_down_run once it has claimed the kill. A run's environment is
the range whose range_id is the run's run_id (docs/api/dashboard-api.md), and tear_down_run stops it
with the lifecycle's kill switch (1.5): an instant, best-effort teardown that force-removes the run's
containers and network with no stop step, tolerating leftovers, which are then reported through the
teardown check (1.4) as the run's cleanup result. The endpoint only needs what this returns, so it
won't change.
"""

import logging
from dataclasses import dataclass

from ocmer.services.range_lifecycle import (
    DockerComposeRangeLifecycle,
    RangeOperationError,
    setup_lifecycle_logging,
)

logger = logging.getLogger("ocmer.lifecycle")


@dataclass(frozen=True)
class Cleanup:
    """How the teardown went, as record_cleanup (ocmer.db.runs) takes it."""

    status: str  # verified, or failed when something was left behind
    error: str | None = None  # what was left behind


class TeardownUnavailable(Exception):
    """The run's environment couldn't be reached (for example, Docker isn't running), so nothing was stopped."""


def tear_down_run(run_id: str, lifecycle=None) -> Cleanup:
    """Kill the run's environment instantly and report whether anything was left behind.

    A run whose environment was never created (a pending run) or is already gone has nothing to
    remove, so its cleanup is verified. Resources left behind don't fail the kill; they are listed,
    so the run's cleanup is recorded as failed and the residue can be removed afterwards. Raises
    TeardownUnavailable when Docker can't be reached, so nothing was stopped. lifecycle is for
    tests; by default it's the Docker Compose lifecycle, with its operations logged to
    lifecycle.log.
    """
    if lifecycle is None:
        try:
            lifecycle = DockerComposeRangeLifecycle()
        except RangeOperationError as error:  # e.g. the backend was started without the repository's files
            raise TeardownUnavailable(str(error)) from error
        setup_lifecycle_logging()

    try:
        report = lifecycle.kill(run_id)
    except RangeOperationError as error:
        raise TeardownUnavailable(str(error).splitlines()[0]) from error

    leftovers = report["leftovers"]
    left = [f"container {name}" for name in leftovers["leftover_containers"]]
    if leftovers["leftover_network"]:
        left.append(f"network {leftovers['leftover_network']}")
    if not left:
        return Cleanup("verified")
    return Cleanup("failed", f"Still present after teardown: {', '.join(left)}.")

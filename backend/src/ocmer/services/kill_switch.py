"""Stopping a run's environment when an operator kills the run (5.4.1).

POST /api/runs/{run_id}/kill calls tear_down_run once it has claimed the kill. A run's environment is
the range whose range_id is the run's run_id (docs/api/dashboard-api.md), and for now tear_down_run only
removes it with the lifecycle's destroy (1.2) and reports what was left behind. The kill switch (1.5)
will replace it with the full stop: ending the scenario's processes, tearing down and verifying the
cleanup. The endpoint only needs what this returns, so it won't change.
"""

import logging
from dataclasses import dataclass

from ocmer.services.range_lifecycle import (
    DockerComposeRangeLifecycle,
    RangeNotFoundError,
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
    """Remove the run's environment and report whether anything was left behind.

    A run whose environment was never created (a pending run) or is already gone has nothing to
    remove, so its cleanup is verified. Raises TeardownUnavailable when Docker can't be reached. lifecycle
    is for tests; by default it's the Docker Compose lifecycle, with its operations logged to
    lifecycle.log.
    """
    if lifecycle is None:
        try:
            lifecycle = DockerComposeRangeLifecycle()
        except RangeOperationError as error:  # e.g. the backend was started without the repository's files
            raise TeardownUnavailable(str(error)) from error
        setup_lifecycle_logging()

    try:
        lifecycle.destroy(run_id)
    except RangeNotFoundError:
        return Cleanup("verified")
    except RangeOperationError as error:
        return _after_failed_destroy(lifecycle, run_id, error)
    return Cleanup("verified")


def _after_failed_destroy(lifecycle, run_id: str, error: RangeOperationError) -> Cleanup:
    """What's left after destroy failed.

    destroy raises the same error when Docker can't be reached and when something couldn't be removed,
    so ask Docker what is still there. Its message, which includes the commands for removing the rest by
    hand, goes to the log; the run's cleanup error just lists what's left.
    """
    logger.warning("range_id=%s op=kill event=destroy_failed error=%s", run_id, error)
    try:
        report = lifecycle.status(run_id)
    except RangeNotFoundError:
        return Cleanup("verified")
    except RangeOperationError as unreachable:
        raise TeardownUnavailable(str(unreachable).splitlines()[0]) from error

    left = [f"container {container['name']}" for container in report["containers"]]
    if report["network"]["exists"]:
        left.append(f"network {report['network']['name']}")
    if not left:
        return Cleanup("verified")
    return Cleanup("failed", f"Still present after teardown: {', '.join(left)}.")

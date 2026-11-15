"""Stopping a run's environment when an operator kills the run (5.4.1).

POST /api/runs/{run_id}/kill calls tear_down_run once it has claimed the kill. A run's environment is
the range whose range_id is the run's run_id (docs/api/dashboard-api.md), and tear_down_run stops it
with the lifecycle's kill switch (1.5): an instant, best-effort teardown that force-removes the run's
containers and network with no stop step. Residue it leaves behind is routed through the normal
cleanup process (1.5.4): the lifecycle's destroy removes it and verifies nothing remains, so an
operator doesn't have to clean up after a kill by hand. Only what the normal teardown can't remove is
recorded as a failed cleanup. The endpoint only needs what this returns, so it won't change.
"""

import logging
from dataclasses import dataclass

from ocmer.services.range_lifecycle import (
    DockerComposeRangeLifecycle,
    RangeError,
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
    """Kill the run's environment instantly, then clean up what's left behind through the normal
    teardown (1.5.4).

    A run whose environment was never created (a pending run) or is already gone has nothing to
    remove, so its cleanup is verified. Residue the instant removal leaves behind is routed through
    the lifecycle's destroy, which removes it and verifies nothing remains; only what destroy can't
    remove is reported, so the run's cleanup is recorded as failed and the residue can be removed
    afterwards. If the instant removal ran out of Docker's time limit, it isn't tried again: what's
    left is reported at once, so the kill ends within its minute (5.14.3). Raises
    TeardownUnavailable when Docker can't be reached, so nothing was stopped.
    lifecycle is for tests; by default it's the Docker Compose lifecycle, with its operations logged
    to lifecycle.log.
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

    if report.get("removal_timed_out"):
        # Docker took the whole time limit over a removal. Trying again through destroy would wait
        # as long once more, and the kill would outlast the minute after which another request may
        # take it over (STALE_KILL_SECONDS). What's left is recorded as a failed cleanup instead.
        return cleanup_result(report["leftovers"])
    return clean_up_leftovers(run_id, report["leftovers"], lifecycle)


def clean_up_leftovers(run_id: str, leftovers: dict, lifecycle) -> Cleanup:
    """Route residue the kill left behind through the normal teardown (1.5.4).

    Nothing left behind needs no cleanup — and the kill already removed the range's registry entry,
    so there is nothing for destroy to find. Otherwise destroy (the graceful teardown) removes the
    residue and verifies nothing remains: a successful destroy is a verified cleanup.

    When destroy doesn't finish, because the residue vanished on its own before it looked
    (RangeNotFoundError) or because it couldn't remove all of it, the environment is killed once
    more to see what's really left now. Nothing left is a verified cleanup, and that kill removes
    the registry entry the first one kept for the residue. Otherwise the cleanup fails, naming only
    what remains. The run was already stopped, so this is a failed cleanup, never a
    TeardownUnavailable.
    """
    if not named_leftovers(leftovers):
        return Cleanup("verified")

    try:
        lifecycle.destroy(run_id)
    except RangeError:  # the residue vanished on its own, or destroy couldn't remove all of it
        return _what_remains(run_id, leftovers, lifecycle)
    return Cleanup("verified")


def _what_remains(run_id: str, leftovers: dict, lifecycle) -> Cleanup:
    """The cleanup after a destroy that didn't finish, from a second kill's view of what's left.

    destroy may have removed some of the residue before failing, or found none left, so the first
    kill's report is out of date. It's used only when Docker can't say what's left anymore.
    """
    try:
        leftovers = lifecycle.kill(run_id)["leftovers"]
    except RangeError:
        pass
    return cleanup_result(leftovers)


def cleanup_result(leftovers: dict) -> Cleanup:
    """The cleanup a leftover report amounts to: verified when it names nothing, otherwise failed,
    listing what is still there. The run pipeline's teardown (5.14.1) records its check this way too.
    """
    left = named_leftovers(leftovers)
    if not left:
        return Cleanup("verified")
    return Cleanup("failed", f"Still present after teardown: {', '.join(left)}.")


def named_leftovers(leftovers: dict) -> list[str]:
    """The resources a leftover report names, the way a run's cleanup error lists them.

    Takes either of the lifecycle's reports: the kill's leftovers, which give each container's name,
    or verify_teardown's, which give its name and state.
    """
    left = [
        f"container {container if isinstance(container, str) else container['name']}"
        for container in leftovers["leftover_containers"]
    ]
    if leftovers["leftover_network"]:
        left.append(f"network {leftovers['leftover_network']}")
    return left

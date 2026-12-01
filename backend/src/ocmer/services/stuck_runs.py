"""Stopping runs that get stuck (5.14.4): the automatic version of Kill run.

A run is stuck when nothing is going to end it:

- It passed its time limit: it's still pending or running settings.run_time_limit_minutes after it
  was created. While the API is up, it checks every settings.stuck_run_check_seconds
  (watch_for_stuck_runs), whoever is carrying the run out.
- Nothing is carrying it out any more. Whatever carries a run out holds the run's lock meanwhile
  (hold_run in ocmer.db.runs), and PostgreSQL lets go of a lock when the process holding it stops.
  So when the API starts, it stops every pending or running run whose lock is free
  (stop_runs_left_behind): the runs it was carrying out when it stopped, one a command-line
  pipeline left when it was ended without cleaning up, and one the command line only handed off
  (scripts/run_scenario.py without --pipeline), which nothing ever carries out. A run a
  command-line pipeline is still carrying out keeps its lock, so it's left alone.

OCMER stops a run the way an operator's kill does (POST /api/runs/{run_id}/kill): it claims the run
as "OCMER" (claim_kill), so whatever is carrying the run out waits and then stops (5.14.3), and it
removes the environment with the kill switch (tear_down_run), which also ends a step in progress
in a target. The run then ends as error with the reason, rather than killed (finish_stop). If
Docker can't be reached, the claim is released and the run stays as it was until it's tried
again. A run an operator is already killing is left to the kill.
"""

import asyncio
import logging
from collections.abc import Callable

import psycopg

from ocmer.config import settings
from ocmer.db.runs import (
    InvalidRunTransition,
    RunNotFound,
    active_run_keys,
    claim_kill,
    finish_stop,
    let_go_of_run,
    overdue_run_keys,
    release_kill,
    try_hold_run,
)
from ocmer.db.setup import with_timeout
from ocmer.services.kill_switch import Cleanup, TeardownUnavailable, tear_down_run

logger = logging.getLogger("ocmer.lifecycle")

# Who a stop's claim names while the environment is being removed. The run page shows it as the
# kill in progress until the run has ended.
STOPPED_BY = "OCMER"

LEFT_BEHIND_REASON = "Stopped by OCMER: the backend restarted and nothing was carrying out this run any more."


def time_limit_reason(minutes: float) -> str:
    """The error reason of a run stopped at its time limit."""
    unit = "minute" if minutes == 1 else "minutes"
    return f"Stopped by OCMER: the run passed its time limit of {minutes:g} {unit}."


def stop_run(
    conn: psycopg.Connection,
    run_key: str,
    reason: str,
    tear_down: Callable[[str], Cleanup] = tear_down_run,
) -> str:
    """Stop a pending or running run as a kill would, and end it as error with the reason.

    Returns what happened:

    - "stopped": the environment was removed and the run ended as error, with the cleanup result.
    - "being_killed": an operator's kill, or another stop, already holds the run, so it's left
      to that.
    - "not_active": the run has finished, or doesn't exist.
    - "unreachable": Docker couldn't be reached, so nothing was removed and the run is as it was.
    - "taken_over": the stop took so long that an operator's kill took the run over. The cleanup
      result is recorded, and the kill ends the run.

    Pass a connection with no transaction open, so the claim is seen at once by whatever is
    carrying the run out. tear_down is for tests.
    """
    try:
        claim = claim_kill(conn, run_key, STOPPED_BY, reason)
    except (RunNotFound, InvalidRunTransition):
        return "not_active"
    if not claim.claimed:
        return "being_killed"

    try:
        cleanup = tear_down(run_key)
    except TeardownUnavailable as error:
        release_kill(conn, run_key, claim)
        logger.warning("range_id=%s op=stop event=docker_unreachable error=%s", run_key, error)
        return "unreachable"
    except BaseException:
        release_kill(conn, run_key, claim)
        raise

    stopped = finish_stop(conn, run_key, claim, reason, cleanup.status, cleanup.error)
    logger.info(
        "range_id=%s op=stop event=%s cleanup=%s reason=%s",
        run_key, "stopped" if stopped else "taken_over", cleanup.status, reason,
    )
    return "stopped" if stopped else "taken_over"


def stop_runs_past_their_time_limit(
    conn: psycopg.Connection,
    *,
    minutes: float | None = None,
    tear_down: Callable[[str], Cleanup] = tear_down_run,
) -> list[str]:
    """Stop every pending or running run created more than minutes ago (by default
    settings.run_time_limit_minutes). Returns the IDs of the runs stopped."""
    if minutes is None:
        minutes = settings.run_time_limit_minutes
    reason = time_limit_reason(minutes)
    return [
        run_key
        for run_key in overdue_run_keys(conn, minutes * 60)
        if _stop_one(conn, run_key, reason, tear_down) == "stopped"
    ]


def stop_runs_left_behind(
    conn: psycopg.Connection,
    *,
    tear_down: Callable[[str], Cleanup] = tear_down_run,
) -> list[str]:
    """Stop every pending or running run that nothing is carrying out any more: whose lock is free.

    For when the API starts, before it can start any run itself. The run's lock is held while it's
    stopped. Returns the IDs of the runs stopped.
    """
    stopped = []
    for run_key in active_run_keys(conn):
        if not try_hold_run(conn, run_key):
            continue  # something is still carrying it out
        try:
            if _stop_one(conn, run_key, LEFT_BEHIND_REASON, tear_down) == "stopped":
                stopped.append(run_key)
        finally:
            let_go_of_run(conn, run_key)
    return stopped


def _stop_one(conn: psycopg.Connection, run_key: str, reason: str, tear_down: Callable[[str], Cleanup]) -> str:
    """stop_run for one of several runs: an unexpected failure is logged, and the others are still stopped."""
    try:
        return stop_run(conn, run_key, reason, tear_down)
    except Exception:
        logger.exception("range_id=%s op=stop event=failed", run_key)
        return "failed"


def on_own_connection(check: Callable[[psycopg.Connection], list[str]]) -> list[str]:
    """Make one of the checks above on a database connection of its own (settings.database_url)."""
    with psycopg.connect(with_timeout(settings.database_url), autocommit=True) as conn:
        return check(conn)


async def watch_for_stuck_runs(check_every: float | None = None) -> None:
    """Stop the runs past their time limit every check_every seconds (by default
    settings.stuck_run_check_seconds), until cancelled. The API runs this while it's up.

    A check that fails is logged, and the next one is made all the same.
    """
    while True:
        await asyncio.sleep(settings.stuck_run_check_seconds if check_every is None else check_every)
        try:
            await asyncio.to_thread(on_own_connection, stop_runs_past_their_time_limit)
        except Exception:
            logger.exception("op=stop event=check_failed")

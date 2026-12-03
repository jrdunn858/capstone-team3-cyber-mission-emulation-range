"""Try a draft on a temporary range before anyone approves it (3.7).

The review page's Try it runs a draft's test cases once, on a range of its own that's removed afterwards,
so the reviewer sees how each would turn out before deciding. Nothing is recorded: a trial makes no run
record, saves no result and changes no approval. A person asks for each trial, after reading the
commands: drafts are never tried on their own, since that would run AI-written commands nobody has read
(Epic 3's rule that a person approves a plan before it runs, 3.4.3).

A trial does what a run does, with the same code:

    create, start   the range lifecycle, under a trial- range ID, as the draft's target template
                    (1.8.1), with its profile, replicas and tool container (environment_settings, as a
                    run's test plan)
    execute         step_execution.execute_test_case (2.6.3), one test case after another
    tear down       run_pipeline.tear_down_environment: remove the range, and check nothing's left

It stops starting test cases once TRIAL_TIME_LIMIT_SECONDS have gone, so the request that asked for it
ends in a few minutes at most; the rest are reported as not run. One trial runs at a time across every
backend that shares the database, since each starts containers on this computer: a trial holds a
PostgreSQL advisory lock while it runs. A trial range that a stopped backend left behind is removed when
the API starts again (remove_trials_left_behind), unless a trial is running then.
"""

import logging
import time
from dataclasses import dataclass
from datetime import UTC, datetime

import psycopg

from ocmer.api.schemas.scenarios import Scenario
from ocmer.db.runs import describe_failure, environment_settings
from ocmer.services import step_execution
from ocmer.services.attacker_event_recorder import AttackerEventRecorder
from ocmer.services.kill_switch import Cleanup
from ocmer.services.range_lifecycle import (
    DockerComposeRangeLifecycle,
    RangeError,
    setup_lifecycle_logging,
)
from ocmer.services.run_pipeline import PipelineLifecycle, tear_down_environment

# The run pipeline's logger, so a trial's records are with the runs' in lifecycle.log.
logger = logging.getLogger("ocmer.lifecycle")

# A trial range's ID starts with this, so it's never taken for a run's (run-...) or a person's.
TRIAL_PREFIX = "trial-"

# The advisory lock a trial holds while it runs: 51406, 0. Two keys, like the run lock (51404 and a
# hash of the run ID, ocmer.db.runs.hold_run), so the two never clash.
TRIAL_LOCK_CLASS = 51406

# Once this long has gone, no more test cases are started, so a trial asked for by a request ends in a
# few minutes at most. The one in progress still finishes, within its steps' own time limits.
TRIAL_TIME_LIMIT_SECONDS = 120

TIME_RAN_OUT = "Not run: the trial's {limit} seconds ran out before it."
NOT_STARTED = "Not run: the temporary range couldn't be started."


@dataclass(frozen=True)
class TrialResult:
    """How one test case turned out in a trial, in the shape of a run's test case result."""

    test_case_id: str
    action: str
    expected_outcome: str
    result: str  # pass, fail, error or not_run
    actual_outcome: str | None
    duration_seconds: float | None
    steps: tuple[step_execution.StepReport, ...] | None = None
    """How each of its steps turned out, as a run saves them (2.6.4): empty for a test case with no
    steps, None for one the trial didn't get to."""


@dataclass(frozen=True)
class Trial:
    """A trial of a draft: each test case's result, why the range couldn't start if it couldn't, and the cleanup."""

    range_id: str
    results: list[TrialResult]
    error: str | None
    cleanup: Cleanup

    @property
    def passed(self) -> bool:
        """Whether every test case passed."""
        return self.error is None and all(result.result == "pass" for result in self.results)


def new_trial_id() -> str:
    """A new trial range ID: trial-YYYYMMDD-HHMMSS-<microseconds>, like a run's key."""
    return f"{TRIAL_PREFIX}{datetime.now(UTC):%Y%m%d-%H%M%S-%f}"


def try_scenario(
    scenario: Scenario,
    lifecycle: PipelineLifecycle | None = None,
    *,
    range_id: str | None = None,
) -> Trial:
    """Run a scenario's test cases once on a temporary range, then remove the range (see the module's description).

    Always tears the range down, whatever happened. When the range can't be created or started, every
    test case is reported as not run and error says why. Anything unexpected is raised again after the
    teardown.
    """
    if lifecycle is None:
        setup_lifecycle_logging()
        lifecycle = DockerComposeRangeLifecycle()
    range_id = range_id or new_trial_id()
    profile, replicas = environment_settings(scenario)
    results: list[TrialResult] = []
    error = None
    logger.info("range_id=%s op=trial event=started scenario=%s", range_id, scenario.scenario_id)
    try:
        try:
            lifecycle.create(
                range_id,
                profile=profile,
                replicas=replicas,
                tool_image=scenario.tool_image,
                target_type=scenario.target_template,
            )
            environment = lifecycle.start(range_id)
        except RangeError as exc:
            error = describe_failure("The temporary range couldn't be started", exc)
        else:
            # A trial has no run, so its steps' events are kept in memory only.
            events = AttackerEventRecorder(range_id)
            started = time.monotonic()
            for test_case in scenario.test_cases:
                if time.monotonic() - started >= TRIAL_TIME_LIMIT_SECONDS:
                    break
                outcome = step_execution.execute_test_case(test_case, environment, events)
                results.append(
                    TrialResult(
                        test_case_id=test_case.test_case_id,
                        action=test_case.action,
                        expected_outcome=test_case.expected_outcome,
                        result=outcome.result,
                        actual_outcome=outcome.observed,
                        duration_seconds=outcome.seconds,
                        steps=outcome.steps,
                    )
                )
    finally:
        cleanup = tear_down_environment(range_id, lifecycle)
    why_not_run = NOT_STARTED if error else TIME_RAN_OUT.format(limit=TRIAL_TIME_LIMIT_SECONDS)
    results += [
        TrialResult(test_case.test_case_id, test_case.action, test_case.expected_outcome, "not_run", why_not_run, None)
        for test_case in scenario.test_cases[len(results):]
    ]
    trial = Trial(range_id=range_id, results=results, error=error, cleanup=cleanup)
    logger.info("range_id=%s op=trial event=finished passed=%s cleanup=%s", range_id, trial.passed, cleanup.status)
    return trial


def try_trial_lock(conn: psycopg.Connection) -> bool:
    """Take the trial lock for conn's session, unless another session holds it. True when it's taken.

    It's held until release_trial_lock, or until the connection closes, even if the process holding
    it dies.
    """
    return bool(
        conn.execute("SELECT pg_try_advisory_lock(%s::integer, 0)", (TRIAL_LOCK_CLASS,)).fetchone()[0]
    )


def release_trial_lock(conn: psycopg.Connection) -> None:
    """Let go of the trial lock conn's session holds."""
    conn.execute("SELECT pg_advisory_unlock(%s::integer, 0)", (TRIAL_LOCK_CLASS,))


def remove_trials_left_behind(conn: psycopg.Connection, lifecycle: PipelineLifecycle | None = None) -> list[str]:
    """Remove the trial ranges a stopped backend left behind, and return their IDs (3.7).

    Only while no trial is running anywhere: it takes the trial lock first, and does nothing if another
    session holds it. The API calls this when it starts. A range whose teardown fails is logged and
    left, to be tried again next time.
    """
    if not try_trial_lock(conn):
        return []
    try:
        if lifecycle is None:
            setup_lifecycle_logging()
            lifecycle = DockerComposeRangeLifecycle()
        left = [
            entry["range_id"] for entry in lifecycle.list()["ranges"] if entry["range_id"].startswith(TRIAL_PREFIX)
        ]
        removed = []
        for range_id in left:
            cleanup = tear_down_environment(range_id, lifecycle)
            if cleanup.status == "verified":
                removed.append(range_id)
            else:
                logger.warning("range_id=%s op=trial event=left_behind error=%s", range_id, cleanup.error)
        return removed
    finally:
        release_trial_lock(conn)

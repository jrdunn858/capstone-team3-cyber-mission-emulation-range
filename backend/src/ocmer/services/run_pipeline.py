"""The run pipeline: carries a run from its record to its end, and cleans up after it (5.14.1).

A run begins as a pending record with its test plan (build_test_plan in ocmer.db.runs, 2.3.3).
run_pipeline does everything after that, in this order:

    provision   create the run's environment under its run ID and start it   provision_environment
    look        the first look at the targets (Epic 4.7.2)                   RunEnvironmentCollector
    start       the environment is up, so the run becomes running            mark_run_started
    execute     the test cases are executed, with a look at the targets      execute_test_cases
                after each one that ran
    finish      passed if every test case passed, otherwise failed           overall_result, finish_run
    look        the last look at the targets, while they still exist
    tear down   remove the environment, check that nothing is left and       tear_down_environment,
                record the result. This step always runs.                    record_cleanup
    footprint   save the run's attack footprint (Epic 4.8.3)                 generate_and_store_attack_footprint

From when the environment is up until the run is finished, the run's CPU and memory are measured
with the Epic 4 resource monitor (RunResourceMonitor, 4.2), and the peaks are saved on the run with
record_metrics (5.14.2). A sample that can't be taken is skipped, and nothing about measuring can
stop a run.

Each look records the targets' state, a probe of each running target and, the first time, the OS
it reports, in the run's environment_events.jsonl (Epic 4.7.2). The first and last come before the
run starts and after it finishes, so their docker exec calls aren't counted in the run's time.
Between them there's a look after each test case that ran, tagged with its ID (2.6.3), which isn't
counted in the test case's own time. After a kill or a failure the last look is made before the
teardown, and finds nothing once a kill has removed the targets. The footprint pairs the run's
attacker events with what the looks observed, each test case's commands with its own look, and is
saved in attack_footprint.json. Nothing about looking or the footprint can stop a run, change how
it ended or keep its environment from being torn down: a look that fails is left out, and so is a
footprint that can't be saved.

When a step can't be done:

- The environment can't be created or started: the run ends as error with the reason, and the
  teardown removes whatever was created.
- An operator kills the run (POST /api/runs/{run_id}/kill, 5.14.3): from the moment the kill is
  claimed, the pipeline's changes to the run are refused (InvalidRunTransition), test case results
  included. The pipeline then waits for the kill to end (unless_killed in ocmer.db.runs):
  - The kill finished: the pipeline stops and leaves the kill record as it is.
  - The kill failed and was released (the endpoint answered 502): the run is still active, so the
    pipeline carries on. It makes the refused change again, and if a result was refused, it
    executes the test cases that still have none.
  - The kill's request never finished (its claim is older than STALE_KILL_SECONDS): the pipeline
    finishes the kill with the operator's record, and tears down itself.
  The pipeline never tears down while a kill is in progress, so the two don't remove the
  environment at the same time, and its check comes after the kill's. It does still tear down
  after a kill, because one that arrives while the environment is being created finds nothing to
  remove.
  A step in progress at the kill ends when the kill removes the target it runs in (2.6.3's steps
  use docker exec), and its result is refused.
- OCMER stops the run because it passed its time limit (ocmer.services.stuck_runs, 5.14.4): the
  same as a kill, except that the run ends as error with the reason.
- Anything unexpected: the run ends as error with the exception as the reason, the teardown
  still runs, and the exception is raised again.

While it carries the run out, the pipeline holds the run's lock (hold_run in ocmer.db.runs).
PostgreSQL lets go of it if the process stops, so when the API starts again it can tell which runs
nothing is carrying out any more, and stops them (5.14.4).

run_pipeline returns when the run has ended and its cleanup is recorded, which can take minutes.
start_pipeline runs it in a background thread instead, so an API request can answer as soon as
the run is created. run_saved_scenario creates the run and runs the pipeline in one call, for
the command line (scripts/run_scenario.py --pipeline).

The test cases are executed by ocmer.services.step_execution (2.6.3): each step's command with
docker exec in its container, judged by its pass check, and each step logged as an attacker event.
"""

import dataclasses
import logging
import threading
from collections.abc import Callable
from contextlib import suppress
from typing import Any, Protocol

import psycopg

from ocmer.config import settings
from ocmer.db.runs import (
    InvalidRunTransition,
    TestPlan,
    build_test_plan,
    describe_failure,
    finish_run,
    hold_run,
    let_go_of_run,
    mark_run_started,
    overall_result,
    pending_test_case_ids,
    provision_environment,
    record_cleanup,
    record_metrics,
    unless_killed,
)
from ocmer.db.run_queries import get_run_statuses
from ocmer.db.setup import with_timeout
from ocmer.services.kill_switch import Cleanup, cleanup_result, named_leftovers
from ocmer.services import step_execution
from ocmer.services.range_lifecycle import (
    DockerComposeRangeLifecycle,
    DuplicateRangeError,
    RangeError,
    RangeLifecycle,
    setup_lifecycle_logging,
)
from ocmer.services.resource_monitor import RunResourceMonitor
from ocmer.services.attack_footprint_repository import generate_and_store_attack_footprint
from ocmer.services.environment_collection import RunEnvironmentCollector

logger = logging.getLogger("ocmer.lifecycle")

# How long the monitor waits between samples, in seconds. A sample itself takes about 2 seconds,
# because docker stats measures CPU over an interval.
MONITOR_INTERVAL_SECONDS = 1.0

# How long the pipeline waits for a sample in progress before it finishes the run. Waiting means
# even a run whose test cases take no time gets the sample that began when its environment came up.
MONITOR_STOP_SECONDS = 10


class PipelineLifecycle(RangeLifecycle, Protocol):
    """What the pipeline needs from the lifecycle: its four operations and the teardown check (1.4)."""

    def verify_teardown(self, range_id: str) -> dict:
        """Report what is left of an environment, without removing anything."""
        ...


def run_pipeline(
    conn: psycopg.Connection,
    test_plan: TestPlan,
    lifecycle: PipelineLifecycle | None = None,
    *,
    save_each_sample: bool = False,
) -> None:
    """Carry a pending run to its end, then tear its environment down and record the cleanup.

    test_plan is the run's, from build_test_plan. Pass a connection with no transaction open (an
    autocommit one, or a new one as the command line's is), so each step is saved as it happens
    and the dashboard can follow the run.

    Returns once the run has ended and its cleanup is recorded. How it ended is on the run record,
    not in a return value: read it with get_run_detail (ocmer.db.run_queries). Only an unexpected
    failure is raised, after the run is saved as error and its environment removed. lifecycle is
    for tests; by default it's the Docker Compose lifecycle, with its operations logged to
    lifecycle.log.

    The run's peak CPU and memory are saved when measuring stops, just before the run is finished.
    With save_each_sample, each sample is also saved as it's taken, on a database connection of its
    own (settings.database_url), so the dashboard shows the peaks while the run is still going.
    start_pipeline does this; a caller whose connection is the only way to the run, as a test's
    is, doesn't.

    The run's lock is held on conn from start to end (5.14.4).
    """
    hold_run(conn, test_plan.run_key)
    try:
        _carry_out(conn, test_plan, lifecycle, save_each_sample)
    finally:
        # A connection that broke has let go already.
        with suppress(psycopg.Error):
            let_go_of_run(conn, test_plan.run_key)


def _carry_out(
    conn: psycopg.Connection,
    test_plan: TestPlan,
    lifecycle: PipelineLifecycle | None,
    save_each_sample: bool,
) -> None:
    """run_pipeline's steps, while it holds the run's lock."""
    run_key = test_plan.run_key
    if lifecycle is None:
        try:
            lifecycle = _default_lifecycle()
        except RangeError as error:  # for example, the backend was started without the repository's files
            _end_as_error(conn, run_key, describe_failure("The environment couldn't be created", error))
            # Without the lifecycle nothing can be created, and nothing can be checked either.
            record_cleanup(conn, run_key, "failed", describe_failure("The teardown couldn't be checked", error))
            _save_attack_footprint_nonfatal(conn, run_key)
            return

    logger.info("range_id=%s op=pipeline event=begin scenario=%s", run_key, test_plan.scenario.scenario_id)
    outcome = "provisioning_failed"  # for the log; the run record says how the run ended
    remove = True
    monitor = None
    environment_collector = None
    try:
        try:
            environment = provision_environment(conn, test_plan, lifecycle, start=True)
        except RangeError as error:
            # provision_environment saved the run as error, with the reason. An environment that
            # already existed under this ID isn't this run's to remove.
            remove = not isinstance(error, DuplicateRangeError)
            return
        monitor = _start_monitor(run_key, lifecycle, save_each_sample)
        # The first look at the targets (4.7.2), before the run starts, so it isn't in the run's time.
        environment_collector = _start_environment_collection(run_key, lifecycle)
        # A look after each test case that ran, tagged with its ID (2.6.3); none without the collector.
        look = None if environment_collector is None else _look_for_test_case(environment_collector)
        # Each change waits out a kill in progress, and is made again if the kill fails.
        unless_killed(conn, run_key, lambda: mark_run_started(conn, run_key))
        unless_killed(
            conn,
            run_key,
            lambda: execute_test_cases(conn, test_plan, environment, look=look),
            # After a failed kill: the test cases with no result yet, the refused one among them.
            again=lambda: execute_test_cases(
                conn, _with_pending_test_cases(conn, test_plan), environment, look=look
            ),
        )
        # Measured while the run is active, so stopped before it's finished.
        _stop_monitor(conn, run_key, monitor)
        monitor = None
        outcome = unless_killed(conn, run_key, lambda: _finish(conn, run_key))
    except InvalidRunTransition:
        # An operator killed the run, or OCMER stopped it (5.14.4). The run record says how it ended.
        outcome = "stopped"
    except BaseException as error:
        outcome = "crashed"
        what_failed = f"The run stopped before it could finish ({type(error).__name__})"
        _end_as_error(conn, run_key, describe_failure(what_failed, error))
        raise
    finally:
        # The last look at the targets (4.7.2): after the run's time, and while they still exist. After
        # a kill or a failure too; a kill that removed the targets leaves nothing to look at.
        _stop_environment_collection(environment_collector)
        # A kill or a failure skipped the stop above. Measuring ends before the teardown.
        _stop_monitor(conn, run_key, monitor)
        # Every change above waited out any kill in progress, so the teardown never overlaps one.
        cleanup = tear_down_environment(run_key, lifecycle, remove=remove)
        record_cleanup(conn, run_key, cleanup.status, cleanup.error)
        _save_attack_footprint_nonfatal(conn, run_key)
        logger.info(
            "range_id=%s op=pipeline event=end outcome=%s cleanup=%s", run_key, outcome, cleanup.status
        )


def _save_attack_footprint_nonfatal(conn: psycopg.Connection, run_key: str) -> None:
    """Save 4.8.3 snapshot after telemetry has stopped and cleanup is recorded.

    Never change run outcome or block teardown when footprint I/O fails.
    An ended run without attacker events is persisted as telemetry=incomplete.
    """
    try:
        generate_and_store_attack_footprint(conn, run_key)
    except Exception as error:
        logger.warning("range_id=%s op=pipeline event=footprint_not_saved error=%s", run_key, error)


# Where each step runs (2.6.2); kept here too, where 2.6.2 first put it.
containers_for_step = step_execution.containers_for_step


def execute_test_cases(
    conn: psycopg.Connection,
    test_plan: TestPlan,
    environment: dict[str, Any],
    *,
    look: Callable[[str], None] | None = None,
) -> None:
    """Execute the run's test cases against its running environment (2.6.3, ocmer.services.step_execution).

    The pipeline calls this once the environment is up and the run is running, with environment as
    the lifecycle's start reports it, each container with its name and role. Each test case's steps
    run in order in their containers, and each test case's result is saved with record_test_result.
    After each test case that ran, look takes a look at the targets for it (the run's environment
    collector, 4.7.2), when the pipeline has one. It returns when every test case has a result. The
    pipeline then finishes the run from the saved results (overall_result) and tears the environment
    down.

    InvalidRunTransition from record_test_result is let through: it means an operator is killing
    the run, or OCMER is stopping it at its time limit, and from that moment no result is recorded.
    The pipeline waits for the kill: if it finishes, the pipeline stops and cleans up. If it fails,
    the pipeline calls this again with only the test cases that still have no result, so the refused
    one runs again (5.14.3). The kill removes the targets and the tool container before anything
    else, which ends a step running in either with docker exec. Any other exception ends the run as
    error, with the exception as the reason.
    """
    step_execution.execute_test_cases(conn, test_plan, environment, look=look)


def tear_down_environment(run_key: str, lifecycle: PipelineLifecycle, *, remove: bool = True) -> Cleanup:
    """Remove what is left of a run's environment and check that nothing remains, as record_cleanup takes it.

    The lifecycle's verify_teardown says what the run has left (1.4). If that's anything, its
    destroy removes it and the check is made again. The last report is the result: verified when
    nothing of the run's is left, otherwise failed, naming what is still there. A run with nothing
    to remove, because its environment was never created or a kill already removed it, only gets
    the first check. If Docker can't say what is left, the cleanup is failed and says so. It's
    never recorded as verified without the check.

    With remove False nothing is removed, only checked, for an environment that isn't this run's.
    """
    try:
        report = lifecycle.verify_teardown(run_key)
        if remove and named_leftovers(report):
            try:
                lifecycle.destroy(run_key)
            except RangeError:
                # Not all of it could be removed, or it went away by itself. The check says which.
                pass
            report = lifecycle.verify_teardown(run_key)
    except RangeError as error:
        return Cleanup("failed", describe_failure("The teardown couldn't be checked", error))

    left = named_leftovers(report)
    if left and not remove:
        return Cleanup("failed", f"Left in place, because it was there before this run: {', '.join(left)}.")
    return cleanup_result(report)


def start_pipeline(test_plan: TestPlan, lifecycle: PipelineLifecycle | None = None) -> threading.Thread:
    """Run the pipeline for a pending run in the background and return at once (for the Run button, 5.5.4).

    Call it after the run is saved, which build_test_plan does on a connection with no transaction
    open. The pipeline uses a database connection of its own, so the request that created the run
    can end. Nothing is raised here: how the run ends is on its record, and an unexpected failure
    goes to the lifecycle log.

    The thread doesn't keep the server from stopping. A run cut short by that is stopped when the
    server starts again (5.14.4). Returns the thread, so a test can wait for it.
    """
    thread = threading.Thread(
        target=_run_in_background,
        args=(test_plan, lifecycle),
        name=f"run-pipeline-{test_plan.run_key}",
        daemon=True,
    )
    thread.start()
    return thread


def start_pipelines_in_turn(
    test_plans: list[TestPlan], lifecycle: PipelineLifecycle | None = None
) -> threading.Thread:
    """Run several pending runs' pipelines one after another in the background, and return at once (5.8.4).

    For a scenario run with each of several settings, to compare them: only one of the runs has an
    environment at a time, as targets have no resource limits yet. Each run is carried out as
    start_pipeline carries one out, on a database connection of its own, once the one before it has
    ended and its environment is removed. A run that's no longer pending when its turn comes (an
    operator killed it, or OCMER stopped it at its time limit) is skipped, and the rest still run.

    Like start_pipeline's, the thread doesn't keep the server from stopping; the runs it hadn't
    finished are stopped when the server starts again (5.14.4). Returns the thread, so a test can
    wait for it.
    """
    thread = threading.Thread(
        target=_run_in_turn,
        args=(list(test_plans), lifecycle),
        name=f"run-pipelines-{test_plans[0].run_key}" if test_plans else "run-pipelines",
        daemon=True,
    )
    thread.start()
    return thread


def _run_in_turn(test_plans: list[TestPlan], lifecycle: PipelineLifecycle | None) -> None:
    for test_plan in test_plans:
        if not _still_pending(test_plan.run_key):
            logger.info("range_id=%s op=pipeline event=skipped reason=no_longer_pending", test_plan.run_key)
            continue
        _run_in_background(test_plan, lifecycle)


def _still_pending(run_key: str) -> bool:
    """Whether a run is still waiting for its turn. When that can't be read, the pipeline is left to find out."""
    try:
        with psycopg.connect(with_timeout(settings.database_url), autocommit=True) as conn:
            return get_run_statuses(conn, [run_key]).get(run_key) == "pending"
    except psycopg.Error:
        logger.exception("range_id=%s op=pipeline event=status_unreadable", run_key)
        return True


def run_saved_scenario(
    conn: psycopg.Connection,
    scenario_key: str,
    *,
    lifecycle: PipelineLifecycle | None = None,
    run_key: str | None = None,
    profile: str | None = None,
    replicas: int | None = None,
    target_template: str | None = None,
) -> TestPlan:
    """Create a run for an approved saved scenario and carry it through the pipeline (2.3.3, 5.14.1).

    profile, replicas and target_template (1.8.1), when given, are used instead of the scenario's.

    Like run_scenario (ocmer.db.runs), but it doesn't stop once the environment is created: it
    returns when the run has ended and its environment is removed. Pass a connection with no
    transaction open, as for run_pipeline.

    Raises what build_test_plan raises (the scenario isn't saved or isn't approved), and a
    lifecycle that can't be set up, before anything is saved. Returns the run's test plan. Read the
    run with get_run_detail for how it ended.
    """
    if lifecycle is None:
        lifecycle = _default_lifecycle()
    test_plan = build_test_plan(
        conn, scenario_key, run_key=run_key, profile=profile, replicas=replicas, target_template=target_template
    )
    run_pipeline(conn, test_plan, lifecycle)
    return test_plan


def _default_lifecycle() -> DockerComposeRangeLifecycle:
    setup_lifecycle_logging()
    return DockerComposeRangeLifecycle()


def _end_as_error(conn: psycopg.Connection, run_key: str, reason: str) -> None:
    """Save the run as error with the reason, unless it has already ended or an operator kills it.

    A kill in progress is waited out first: if it fails, the error is saved then."""
    try:
        unless_killed(conn, run_key, lambda: finish_run(conn, run_key, "error", error_reason=reason))
    except InvalidRunTransition:
        pass


def _finish(conn: psycopg.Connection, run_key: str) -> str:
    """Finish the run from its saved results, as passed or failed, and return which."""
    with conn.transaction():
        outcome = overall_result(conn, run_key)
        finish_run(conn, run_key, outcome)
    return outcome


def _with_pending_test_cases(conn: psycopg.Connection, test_plan: TestPlan) -> TestPlan:
    """The test plan with only the test cases that have no result yet."""
    pending = set(pending_test_case_ids(conn, test_plan.run_key))
    test_cases = [case for case in test_plan.scenario.test_cases if case.test_case_id in pending]
    return dataclasses.replace(test_plan, scenario=test_plan.scenario.model_copy(update={"test_cases": test_cases}))


def _start_environment_collection(
    run_key: str, lifecycle: PipelineLifecycle
) -> RunEnvironmentCollector | None:
    """Capture observed target identity, state and responsiveness (Epic 4.7.2).

    Best-effort only: a broken probe or logging failure must not affect a run.
    """
    try:
        collector = RunEnvironmentCollector(run_key, lifecycle)
        collector.start()
        return collector
    except Exception as error:
        logger.warning("range_id=%s op=environment_collection event=start_failed error=%s", run_key, error)
        return None


def _look_for_test_case(collector: RunEnvironmentCollector) -> Callable[[str], None]:
    """A look at the targets for one test case, given its ID (2.6.3): the collector's capture, tagged with it.

    The step runner calls it after each test case that ran, and logs and skips one that fails.
    """
    return lambda test_case_id: collector.capture(test_case_id=test_case_id)


def _stop_environment_collection(collector: RunEnvironmentCollector | None) -> None:
    """Take a final observation before teardown, without interrupting evaluation."""
    if collector is None:
        return
    try:
        collector.stop()
    except Exception as error:
        logger.warning("range_id=%s op=environment_collection event=stop_failed error=%s", collector.run_id, error)


def _start_monitor(
    run_key: str, lifecycle: PipelineLifecycle, save_each_sample: bool
) -> RunResourceMonitor | None:
    """Start measuring the run's environment (5.14.2). Returns None if the monitor can't start,
    which only means the run isn't measured."""
    try:
        monitor = RunResourceMonitor(
            run_key,
            run_key,  # the run's environment is the range with the run's ID
            lifecycle,
            interval_seconds=MONITOR_INTERVAL_SECONDS,
            on_sample=_save_sample(run_key) if save_each_sample else None,
        )
        monitor.start()
    except Exception as error:
        logger.warning("range_id=%s op=pipeline event=not_measured error=%s", run_key, error)
        return None
    return monitor


def _stop_monitor(conn: psycopg.Connection, run_key: str, monitor: RunResourceMonitor | None) -> None:
    """Stop measuring and save the run's peaks on it. Never raises: a run whose peaks can't be
    saved carries on without them."""
    if monitor is None:
        return
    if not monitor.stop(timeout=MONITOR_STOP_SECONDS):
        logger.warning(
            "range_id=%s op=pipeline event=sample_unfinished after_seconds=%s", run_key, MONITOR_STOP_SECONDS
        )
    peaks = monitor.summary()
    try:
        record_metrics(
            conn, run_key, peak_cpu_percent=peaks["peak_cpu_percent"], peak_memory_mb=peaks["peak_memory_mb"]
        )
    except Exception as error:
        logger.warning("range_id=%s op=pipeline event=peaks_not_saved error=%s", run_key, error)


def _save_sample(run_key: str) -> Callable[[dict[str, Any]], None]:
    """Save each sample on the run as the monitor takes it, on a database connection of its own, so
    the dashboard shows the peaks during the run. record_metrics keeps only the highest."""

    def save(sample: dict[str, Any]) -> None:
        with psycopg.connect(with_timeout(settings.database_url), autocommit=True) as conn:
            record_metrics(
                conn, run_key, peak_cpu_percent=sample["cpu_percent"], peak_memory_mb=sample["memory_mb"]
            )

    return save


def _run_in_background(test_plan: TestPlan, lifecycle: PipelineLifecycle | None) -> None:
    try:
        # Autocommit, so each step is saved as it happens.
        with psycopg.connect(with_timeout(settings.database_url), autocommit=True) as conn:
            run_pipeline(conn, test_plan, lifecycle, save_each_sample=True)
    except Exception:
        # Nothing waits for this thread, so the log is the only place left to report to. Whatever
        # the pipeline could save is already on the run record.
        logger.exception("range_id=%s op=pipeline event=crashed", test_plan.run_key)

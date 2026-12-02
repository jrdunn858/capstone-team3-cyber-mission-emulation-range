"""Create run records, build test plans, and move runs through their statuses (2.3.3, 2.4.4, 2.4.5).

A run record (one row in ocmer.scenario_executions) is created with a unique
run ID *before* the target environment is provisioned, so every run can be
listed, opened and killed even if the environment never comes up:

    plan     -> create_run(...)      status pending (approved plans only)
             -> environment starts    mark_run_started(...)
             -> each test case ends   record_test_result(...)
             -> run ends             finish_run(..., "passed"/"failed"/"error")
                or an operator kills it claim_kill(...), then finish_kill(...)
                or OCMER stops it     claim_kill(..., "OCMER", ...), then finish_stop(...)
             -> teardown is checked   record_cleanup(...)

Each function checks the status it expects, so a finished run can't be
restarted or updated a second time. The run pipeline (ocmer.services.run_pipeline,
5.14.1) makes these calls in this order for a run it carries out, and a run that
ends as error can say why (finish_run's error_reason).

The kill endpoint (POST /api/runs/{run_id}/kill) claims the kill before it tears
the environment down, so only one request does the teardown. While a kill is in
progress the run can't be started, given test case results or finished any other
way, and if the environment can't be stopped, release_kill leaves the run as it
was. Whatever carries the run out waits such a kill out (wait_for_kill,
unless_killed, 5.14.3): it stops if the kill finishes, and carries on if the kill
is released.

OCMER stops a stuck run the same way (ocmer.services.stuck_runs, 5.14.4), but the
run ends as error with the reason (finish_stop). Whatever carries a run out holds
the run's lock meanwhile (hold_run), so a run nothing is carrying out any more can
be told apart from one that is still going.

Creating a run also records a pending result for each of the scenario's test
cases, so the run shows every test case from the start. Finishing the run marks
the ones that never executed as not_run.

The run's peak CPU and memory use can be recorded at any time with
record_metrics. The dashboard API shows all of this on the run detail page
(GET /api/runs/{run_id}, see ocmer.db.run_queries).
"""

import json
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Mapping, TypeVar

import psycopg
from psycopg.types.json import Jsonb

from ocmer.api.schemas.scenarios import Scenario
from ocmer.db.approvals import PlanNotFound
from ocmer.db.scenarios import load_scenario, save_scenario
from ocmer.services.range_lifecycle import (
    DockerComposeRangeLifecycle,
    RangeError,
    RangeLifecycle,
    setup_lifecycle_logging,
)
from ocmer.services.scenario_validation import validate_scenario
from ocmer.services.target_types import DEFAULT_TARGET_TYPE, get_target_type

from ocmer.services.run_environment import record_provisioning_settings

RUN_STATUSES = frozenset({"pending", "running", "passed", "failed", "killed", "error"})
FINISHED_STATUSES = frozenset({"passed", "failed", "killed", "error"})
ACTIVE_STATUSES = frozenset({"pending", "running"})
TEST_CASE_RESULTS = frozenset({"pass", "fail", "error", "not_run"})
CLEANUP_STATUSES = frozenset({"verified", "failed"})

# The Evaluation Framework's (4.1) result for a test case, as the result record_test_result takes.
# An interrupted test case didn't complete, so it can't pass.
EVALUATION_RESULTS = {"PASS": "pass", "FAIL": "fail", "INTERRUPTED": "error"}

# A kill claimed longer ago than this is from a request that never finished (for example, the server
# stopped during the teardown), so a new kill request can take it over.
STALE_KILL_SECONDS = 60

# How often wait_for_kill checks a run while a kill of it is in progress, in seconds.
KILL_CHECK_SECONDS = 0.5

_KILL_STATE = (
    "SELECT status, killed_at, killed_at < clock_timestamp() - make_interval(secs => %s)"
    " FROM ocmer.scenario_executions WHERE run_key = %s"
)

_Result = TypeVar("_Result")

# The run page shows an error reason whole, and Docker's own output can run to pages (a failed
# image build), so describe_failure keeps a reason to this many characters.
ERROR_REASON_MAX_LENGTH = 1000

_KILL_RECORD = "SELECT status, killed_by, killed_at, kill_reason FROM ocmer.scenario_executions WHERE run_key = %s"


class RunNotFound(LookupError):
    """No run record with this run_key."""


class InvalidRunTransition(ValueError):
    """The run isn't in a status that allows this change."""


class UnknownTestCase(LookupError):
    """The run's scenario has no test case with this ID."""


class PlanNotApproved(ValueError):
    """The plan is waiting for approval or was rejected, so it can't be run (5.5.1)."""


@dataclass(frozen=True)
class NewRun:
    """The created run record. Keep the run_key: it's the ID everything uses."""

    execution_id: str
    run_key: str
    status: str


@dataclass(frozen=True)
class TestPlan:
    """A test plan built from an approved scenario and its pending run record (2.3.3).

    tool_image is the scenario's tool image (2.6.2), or None when it has none. target_template is
    the target type the run's environment is built as (1.8.1): the scenario's own, or the one the
    run was given.
    """

    plan_id: str
    execution_id: str
    run_key: str
    status: str
    scenario: Scenario
    profile: str
    replicas: int
    tool_image: str | None = None
    target_template: str = DEFAULT_TARGET_TYPE


def create_run(conn: psycopg.Connection, plan_id: str, *, run_key: str | None = None) -> NewRun:
    """Create the run record for one scenario, in status pending.

    Call this *before* the environment is provisioned. The scenario's title,
    target template and environment settings are copied onto the run, so an
    old run still shows what it ran with even if the scenario changes later.
    Each test case is copied too, as a pending result with its ID, order, action
    and expected outcome. The run and its results are saved in one transaction.

    Only an approved plan can be run. One waiting for approval or rejected raises
    PlanNotApproved, and nothing is saved.
    """
    with conn.transaction():
        plan = conn.execute(
            """
            SELECT p.title, t.template_key, c.settings, p.scenario_key, p.approval_status
            FROM ocmer.test_plans p
            JOIN ocmer.environment_configurations c ON c.config_id = p.config_id
            JOIN ocmer.target_templates t ON t.template_id = c.template_id
            WHERE p.plan_id = %s
            FOR SHARE OF p
            """,
            (plan_id,),
        ).fetchone()
        if plan is None:
            raise RunNotFound(f"No test plan with plan_id {plan_id!r}; save the scenario first")
        title, template_key, environment_settings, scenario_key, approval_status = plan
        # An AI draft waits for a person to approve it, and a rejected plan never runs (5.5.1).
        # The row lock above keeps the plan from being updated or decided until this run is saved, so
        # the run's copy is one version of the plan, and the version that was approved.
        if approval_status != "approved":
            state = "waiting for approval" if approval_status == "pending_approval" else approval_status
            raise PlanNotApproved(f"Scenario {scenario_key} is {state}; only approved scenarios can be run")

        if run_key is None:
            # The time makes each run ID unique without a counter to reset.
            run_key = f"run-{datetime.now(UTC):%Y%m%d-%H%M%S-%f}"

        row = conn.execute(
            """
            INSERT INTO ocmer.scenario_executions
                (run_key, plan_id, scenario_title_snapshot, template_key_snapshot,
                 environment_settings_snapshot)
            VALUES (%s, %s, %s, %s, %s)
            RETURNING execution_id, status
            """,
            (run_key, plan_id, title, template_key, json.dumps(environment_settings)),
        ).fetchone()

        # The expected outcome is the scenario's own wording. The outcome code is only a
        # fallback, so a run can still be created if a test case has no wording saved.
        conn.execute(
            """
            INSERT INTO ocmer.execution_test_results
                (execution_id, test_case_key, execution_order, action, expected_outcome)
            SELECT %s, pc.test_case_key, pc.execution_order, tc.objective,
                   COALESCE(tc.expected_outcome_detail, tc.expected_outcome)
            FROM ocmer.test_plan_cases pc
            JOIN ocmer.test_cases tc ON tc.test_case_id = pc.test_case_id
            WHERE pc.plan_id = %s
            """,
            (row[0], plan_id),
        )
    return NewRun(execution_id=str(row[0]), run_key=run_key, status=row[1])


def create_run_for_scenario(
    conn: psycopg.Connection,
    scenario: Scenario | Mapping[str, Any] | str | bytes | Path,
    *,
    run_key: str | None = None,
) -> NewRun:
    """Validate a scenario and create a run record for it (2.2.1, 2.4.4).

    When the scenario violates the schema, ``ScenarioValidationError`` is raised
    before anything is saved or started, so the run does not start.
    If the validated scenario is not yet saved in ``ocmer.test_plans``, it is
    saved first; otherwise the existing plan is reused.
    """
    validated = validate_scenario(scenario)
    row = conn.execute(
        "SELECT plan_id FROM ocmer.test_plans WHERE scenario_key = %s",
        (validated.scenario_id,),
    ).fetchone()
    if row is None:
        plan_id = save_scenario(conn, validated)
    else:
        # Ensure the stored scenario also still satisfies validation.
        load_scenario(conn, validated.scenario_id)
        plan_id = str(row[0])
    return create_run(conn, plan_id, run_key=run_key)


def environment_settings(scenario: Scenario) -> tuple[str, int]:
    """The profile and number of targets a scenario's environment starts with: its settings, or baseline and 1.

    A run (build_test_plan) and a trial of a draft (ocmer.services.scenario_trial, 3.7) both start
    their environment this way.
    """
    config = scenario.environment_config
    return config.get("profile", "baseline"), int(config.get("replicas", 1))


def build_test_plan(
    conn: psycopg.Connection,
    scenario_key: str,
    *,
    run_key: str | None = None,
    profile: str | None = None,
    replicas: int | None = None,
    target_template: str | None = None,
) -> TestPlan:
    """Build a test plan from an approved saved scenario and create its pending run record (2.3.3).

    Looks up the saved scenario by ID or name, calls create_run (which raises
    PlanNotApproved if the scenario is waiting for approval or rejected), and
    packages the loaded scenario with its run record and lifecycle settings.

    The run's environment is built as the scenario's target template, or as
    target_template when one is given (1.8.1), which the run then records as its
    template. One that isn't a target type raises UnknownTargetType (a ValueError)
    before anything is saved.

    All of it is one transaction, so if any step fails nothing is saved. Like
    create_run, it commits on its own unless the caller already has a transaction
    open, so the run is saved before its environment is provisioned.
    """
    if target_template is not None:
        get_target_type(target_template)
    with conn.transaction():
        row = conn.execute(
            """
            SELECT plan_id, scenario_key
            FROM ocmer.test_plans
            WHERE scenario_key = %s OR title = %s
            ORDER BY (scenario_key = %s) DESC, created_at ASC
            LIMIT 1
            """,
            (scenario_key, scenario_key, scenario_key),
        ).fetchone()
        if row is None:
            raise PlanNotFound(f"Scenario {scenario_key} not found")

        plan_id, stored_key = str(row[0]), str(row[1])
        run = create_run(conn, plan_id, run_key=run_key)
        scenario = load_scenario(conn, stored_key)
        if scenario is None:
            raise PlanNotFound(f"Scenario {stored_key} not found")

        scenario_profile, scenario_replicas = environment_settings(scenario)
        resolved_profile = profile or scenario_profile
        resolved_replicas = replicas if replicas is not None else scenario_replicas

        # Epic 4.5.1: save the resolved environment settings
        # before Docker provisioning begins.
        record_provisioning_settings(
            conn,
            run.run_key,
            profile=resolved_profile,
            replicas=resolved_replicas,
        )
        # create_run recorded the scenario's template on the run; a run given another one records that
        # instead (1.8.1), so the run says what it was built as.
        resolved_template = target_template or scenario.target_template
        if resolved_template != scenario.target_template:
            record_target_template(conn, run.run_key, resolved_template)


    return TestPlan(
        plan_id=plan_id,
        execution_id=run.execution_id,
        run_key=run.run_key,
        status=run.status,
        scenario=scenario,
        profile=resolved_profile,
        replicas=resolved_replicas,
        # Already on the run's record: create_run copies all of the scenario's settings onto it.
        tool_image=scenario.tool_image,
        target_template=resolved_template,
    )


def record_target_template(conn: psycopg.Connection, run_key: str, target_template: str) -> None:
    """Record the target template a pending run's environment is built as, when it isn't its scenario's (1.8.1).

    The run's page and the runs list show it, as they show the scenario's template for any other run.
    Raises InvalidRunTransition when the run isn't pending, or an operator is killing it.
    """
    updated = conn.execute(
        """
        UPDATE ocmer.scenario_executions SET template_key_snapshot = %s
        WHERE run_key = %s AND status = 'pending' AND killed_at IS NULL
        RETURNING run_key
        """,
        (target_template, run_key),
    ).fetchone()
    if updated is None:
        raise InvalidRunTransition(f"Run {run_key} isn't pending, so its target template can't be changed")


def run_scenario(
    conn: psycopg.Connection,
    scenario_key: str,
    *,
    lifecycle: RangeLifecycle | None = None,
    run_key: str | None = None,
    profile: str | None = None,
    replicas: int | None = None,
    start: bool = False,
    target_template: str | None = None,
) -> tuple[TestPlan, dict[str, Any]]:
    """Build a test plan from an approved scenario and hand it to the lifecycle interface (2.3.3).

    Pass a connection with no transaction open, as the CLI does. Then the run is saved
    before the environment is provisioned, other connections such as the dashboard can
    see it meanwhile, and if provisioning fails the run is saved as error.
    """
    test_plan = build_test_plan(
        conn,
        scenario_key,
        run_key=run_key,
        profile=profile,
        replicas=replicas,
        target_template=target_template,
    )
    if lifecycle is None:
        setup_lifecycle_logging()
        lifecycle = DockerComposeRangeLifecycle()

    return test_plan, provision_environment(conn, test_plan, lifecycle, start=start)


def provision_environment(
    conn: psycopg.Connection,
    test_plan: TestPlan,
    lifecycle: RangeLifecycle,
    *,
    start: bool = False,
) -> dict[str, Any]:
    """Create the environment for a test plan's run, under the run's ID, and start it if asked (2.3.3).

    The environment is the plan's target type (1.8.1), with its profile and replicas, and its tool
    container when the plan has a tool image (2.6.2). Returns the environment as the lifecycle
    reports it. If it can't be
    created or started, the run is saved as error with the reason, and the lifecycle's error is
    raised again.

    A failed creation leaves nothing behind, but a failed start leaves the created environment
    in place, stopped. The run pipeline (ocmer.services.run_pipeline) removes it. Without the
    pipeline it stays until it's destroyed.
    """
    step = "created"
    try:
        environment = lifecycle.create(
            test_plan.run_key,
            profile=test_plan.profile,
            replicas=test_plan.replicas,
            tool_image=test_plan.tool_image,
            target_type=test_plan.target_template,
        )
        if start:
            step = "started"
            environment = lifecycle.start(test_plan.run_key)
    except RangeError as error:
        reason = describe_failure(f"The environment couldn't be {step}", error)
        # If an operator killed the run meanwhile, its kill record already says how it ended. A
        # kill that fails leaves the run active, so the error is saved once it's released.
        with suppress(InvalidRunTransition):
            unless_killed(
                conn,
                test_plan.run_key,
                lambda: finish_run(conn, test_plan.run_key, "error", error_reason=reason),
            )
        raise

    return environment


def describe_failure(what_failed: str, error: BaseException) -> str:
    """Why a run ended as error, for finish_run: what couldn't be done, then the error's own message.

    The message is put on one line. A lifecycle error starts with what happened to the
    environment and ends with Docker's own words, so a reason too long to show whole keeps
    both ends.
    """
    message = " ".join(str(error).split())
    reason = f"{what_failed}: {message}" if message else what_failed
    if len(reason) > ERROR_REASON_MAX_LENGTH:
        gap = " ... "
        start = (ERROR_REASON_MAX_LENGTH - len(gap)) // 3
        end = ERROR_REASON_MAX_LENGTH - len(gap) - start
        reason = f"{reason[:start]}{gap}{reason[-end:]}"
    return reason


def mark_run_started(conn: psycopg.Connection, run_key: str) -> None:
    """Move a pending run to running and stamp its start time.

    The Testing Center calls this once the environment is up and it is about
    to execute the first test case.
    """
    with conn.transaction():
        updated = conn.execute(
            """
            UPDATE ocmer.scenario_executions
            SET status = 'running', started_at = now()
            WHERE run_key = %s AND status = 'pending' AND killed_at IS NULL
            RETURNING run_key
            """,
            (run_key,),
        ).fetchone()
    if updated is None:
        raise InvalidRunTransition(
            f"Run {run_key!r} is not pending, so it can't be started. "
            "(It may not exist, may already be running or finished, or an operator may be killing it.)"
        )


def finish_run(
    conn: psycopg.Connection,
    run_key: str,
    status: str,
    *,
    killed_by: str | None = None,
    kill_reason: str | None = None,
    error_reason: str | None = None,
) -> None:
    """Record the end of a run: passed, failed, error, or killed by an operator.

    Only pending or running runs can be finished. The run's end time is
    stamped here, so a killed run keeps who killed it and why alongside the
    results recorded up to that point. Test cases that never executed are
    marked not_run, so a finished run has no pending test cases.

    killed needs killed_by and kill_reason. If the kill was claimed with
    claim_kill, the claim's who, when and why are kept. While a kill is in
    progress, the run can only be finished as killed.

    error can take error_reason, saying why the run couldn't be carried out (for
    example, its environment couldn't be started; see describe_failure). Leave it
    out when there's nothing to say. No other status has one.
    """
    if status not in FINISHED_STATUSES:
        raise ValueError(f"{status!r} is not a finished status; use one of {sorted(FINISHED_STATUSES)}")
    killed = status == "killed"
    if killed and not (killed_by and kill_reason):
        raise ValueError("A killed run needs killed_by and kill_reason")
    if error_reason is not None:
        if status != "error":
            raise ValueError(f"Only an error run has an error reason, not a {status} one")
        if not error_reason.strip():
            raise ValueError("An error reason can't be blank; leave it out instead")

    with conn.transaction():
        updated = conn.execute(
            """
            UPDATE ocmer.scenario_executions
            SET status = %(status)s,
                completed_at = COALESCE(completed_at, now()),
                error_reason = %(error_reason)s,
                killed_by = CASE WHEN %(killed)s THEN COALESCE(killed_by, %(killed_by)s) ELSE killed_by END,
                killed_at = CASE WHEN %(killed)s THEN COALESCE(killed_at, now()) ELSE killed_at END,
                kill_reason = CASE WHEN %(killed)s THEN COALESCE(kill_reason, %(kill_reason)s) ELSE kill_reason END
            WHERE run_key = %(run_key)s AND status IN ('pending', 'running') AND (%(killed)s OR killed_at IS NULL)
            RETURNING execution_id
            """,
            {
                "status": status,
                "killed": killed,
                "killed_by": killed_by,
                "kill_reason": kill_reason,
                "error_reason": error_reason,
                "run_key": run_key,
            },
        ).fetchone()
        if updated is None:
            raise InvalidRunTransition(
                f"Run {run_key!r} is not pending or running, so it can't be finished. "
                "(It may not exist, may already be finished, or an operator may be killing it.)"
            )
        _mark_unexecuted_as_not_run(conn, updated[0])


def _mark_unexecuted_as_not_run(conn: psycopg.Connection, execution_id: str) -> None:
    """Whatever hasn't executed was skipped because the run ended first (a kill, an error, ...)."""
    conn.execute(
        "UPDATE ocmer.execution_test_results SET result = 'not_run'"
        " WHERE execution_id = %s AND result = 'pending'",
        (execution_id,),
    )


@dataclass(frozen=True)
class KillClaim:
    """A run's kill record, from claim_kill or finish_kill.

    claimed is False when another request is already killing the run, so this
    one must not tear the environment down again. status is the run's status,
    and the kill fields are the record as saved.
    """

    claimed: bool
    status: str
    killed_by: str
    killed_at: datetime
    kill_reason: str


def claim_kill(conn: psycopg.Connection, run_key: str, killed_by: str, kill_reason: str) -> KillClaim:
    """Start killing a pending or running run: record who is killing it, when and why.

    Call it before tearing the run's environment down, outside any open
    transaction, so the claim is saved at once and every other request sees it.
    Only one request can hold the claim: a repeated or simultaneous kill
    request gets the first one's record with claimed False. A claim older than
    STALE_KILL_SECONDS is taken over, since the request that made it never
    finished. Afterwards, call finish_kill once the environment is down, or
    release_kill if it couldn't be stopped.

    killed_at is the moment of the claim (the clock, not the transaction's start
    time), which also tells one claim from another.

    Raises RunNotFound if no run has this ID, and InvalidRunTransition if the
    run has already finished.
    """
    if not (killed_by and kill_reason):
        raise ValueError("A kill needs killed_by and kill_reason")

    while True:
        with conn.transaction():
            claim = conn.execute(
                """
                UPDATE ocmer.scenario_executions
                SET killed_by = %s, killed_at = clock_timestamp(), kill_reason = %s
                WHERE run_key = %s AND status IN ('pending', 'running')
                  AND (killed_at IS NULL OR killed_at < clock_timestamp() - make_interval(secs => %s))
                RETURNING status, killed_by, killed_at, kill_reason
                """,
                (killed_by, kill_reason, run_key, STALE_KILL_SECONDS),
            ).fetchone()
            if claim is not None:
                return KillClaim(True, *claim)
            run = conn.execute(_KILL_RECORD, (run_key,)).fetchone()
        if run is None:
            raise RunNotFound(f"No run with run_key {run_key!r}")
        if run[0] not in ACTIVE_STATUSES:
            raise InvalidRunTransition(f"Run {run_key} is {run[0]}; only pending or running runs can be killed")
        if run[2] is not None:
            return KillClaim(False, *run)
        # The other request's claim was released between the two statements, so try to claim again.


def finish_kill(
    conn: psycopg.Connection,
    run_key: str,
    claim: KillClaim,
    cleanup_status: str,
    cleanup_error: str | None = None,
) -> KillClaim:
    """Finish a claimed kill once the environment is down, and return the kill record as saved.

    The run becomes killed with the claim's who, when and why, and the teardown's
    result is recorded (see record_cleanup).

    If this claim went stale and another request took the kill over, whichever
    finishes first kills the run, and the run keeps the newest claim's record.
    The one that finishes later replaces the cleanup result, since its check is
    the more recent. Both get the same record back.

    Raises InvalidRunTransition if the run finished some other way, which can
    only happen once the claim is gone. The cleanup result is still recorded,
    since the environment was torn down.
    """
    with conn.transaction():
        try:
            finish_run(conn, run_key, "killed", killed_by=claim.killed_by, kill_reason=claim.kill_reason)
        except InvalidRunTransition:
            pass  # Already finished: the record below says how.
        record_cleanup(conn, run_key, cleanup_status, cleanup_error)
        record = conn.execute(_KILL_RECORD, (run_key,)).fetchone()
    if record[0] != "killed":
        raise InvalidRunTransition(f"Run {run_key} is {record[0]}; only pending or running runs can be killed")
    return KillClaim(True, *record)


def release_kill(conn: psycopg.Connection, run_key: str, claim: KillClaim) -> None:
    """Undo claim_kill when the run's environment couldn't be stopped.

    The run stays pending or running with no kill record, so it can be killed
    again. Only this claim is released: if another request has taken it over,
    nothing changes.
    """
    with conn.transaction():
        conn.execute(
            """
            UPDATE ocmer.scenario_executions
            SET killed_by = NULL, killed_at = NULL, kill_reason = NULL
            WHERE run_key = %s AND status IN ('pending', 'running') AND killed_at = %s
            """,
            (run_key, claim.killed_at),
        )


def finish_stop(
    conn: psycopg.Connection,
    run_key: str,
    claim: KillClaim,
    error_reason: str,
    cleanup_status: str,
    cleanup_error: str | None = None,
) -> bool:
    """Finish a stop that OCMER claimed with claim_kill, once the environment is down (5.14.4).

    OCMER stops a stuck run the way a kill does, holding it with a claim while the environment is
    torn down, but the run ends as error with error_reason instead of killed. The claim's who,
    when and why are cleared, since no operator killed the run, test cases that never executed
    become not_run, and the teardown's result is recorded (see record_cleanup).

    Returns False if this claim no longer holds the run, because it went stale and an operator's
    kill took it over, or the run finished some other way. Then only the cleanup result is
    recorded, since the environment was torn down.
    """
    if not error_reason.strip():
        raise ValueError("A stopped run needs a reason")

    with conn.transaction():
        stopped = conn.execute(
            """
            UPDATE ocmer.scenario_executions
            SET status = 'error', completed_at = COALESCE(completed_at, now()), error_reason = %s,
                killed_by = NULL, killed_at = NULL, kill_reason = NULL
            WHERE run_key = %s AND status IN ('pending', 'running') AND killed_at = %s
            RETURNING execution_id
            """,
            (error_reason, run_key, claim.killed_at),
        ).fetchone()
        if stopped is not None:
            _mark_unexecuted_as_not_run(conn, stopped[0])
        record_cleanup(conn, run_key, cleanup_status, cleanup_error)
    return stopped is not None


def _pause_while_killing(seconds: float) -> None:
    """How wait_for_kill waits between checks. Tests replace it to act out a kill meanwhile."""
    time.sleep(seconds)


def wait_for_kill(conn: psycopg.Connection, run_key: str) -> str:
    """Wait while an operator's kill of the run is in progress, and say how it ended (5.14.3).

    Checks the run every KILL_CHECK_SECONDS until one of these is true, and returns it:

    - "free": no kill was in progress, so it returned at once.
    - "ended": the run has finished: killed, or some other way.
    - "released": the kill couldn't stop the environment and was released (release_kill), so the
      run is still pending or running, with no kill record.
    - "abandoned": the kill was claimed more than STALE_KILL_SECONDS ago, so the request that made
      it never finished (see claim_kill). finish_abandoned_kill finishes it.

    A kill request ends one way or the other within STALE_KILL_SECONDS, so this waits no longer
    than that. Pass a connection with no transaction open, so each check sees what the kill
    request has saved meanwhile. Raises RunNotFound if no run has this ID.
    """
    waited = False
    while True:
        with conn.transaction():
            run = conn.execute(_KILL_STATE, (STALE_KILL_SECONDS, run_key)).fetchone()
        if run is None:
            raise RunNotFound(f"No run with run_key {run_key!r}")
        status, killed_at, abandoned = run
        if status not in ACTIVE_STATUSES:
            return "ended"
        if killed_at is None:
            return "released" if waited else "free"
        if abandoned:
            return "abandoned"
        waited = True
        _pause_while_killing(KILL_CHECK_SECONDS)


def finish_abandoned_kill(conn: psycopg.Connection, run_key: str) -> None:
    """Finish a kill whose request never did, keeping the claim's who, when and why (5.14.3).

    For a claim older than STALE_KILL_SECONDS (wait_for_kill says "abandoned"): the operator wanted
    the run stopped, so whatever carries the run out finishes the kill and then tears the
    environment down itself. If the run has finished meanwhile, or the claim is gone, nothing
    changes.
    """
    with conn.transaction():
        record = conn.execute(_KILL_RECORD, (run_key,)).fetchone()
    if record is None or record[2] is None:
        return  # no such run, or the claim was released just now
    with suppress(InvalidRunTransition):  # the run has finished meanwhile
        finish_run(conn, run_key, "killed", killed_by=record[1], kill_reason=record[3])


def unless_killed(
    conn: psycopg.Connection,
    run_key: str,
    change: Callable[[], _Result],
    again: Callable[[], _Result] | None = None,
) -> _Result:
    """Make a change to a run, waiting out an operator's kill that is in progress (5.14.3).

    change makes the change, for example lambda: mark_run_started(conn, run_key). If it's refused
    (InvalidRunTransition) because a kill holds the run, this waits for the kill to end
    (wait_for_kill):

    - The kill finished: the refusal is raised again, so the caller stops.
    - The kill failed and was released: the change is made again, with again if it's given, so
      the run is still carried out, as the kill's 502 answer tells the operator.
    - The kill's request never finished: the kill is finished with its record
      (finish_abandoned_kill), and the refusal is raised again.

    A refusal with no kill in progress is tried once more, in case a kill was released in between,
    and then raised. Returns what the change returns.
    """
    attempt = change
    retried_without_kill = False
    while True:
        try:
            return attempt()
        except InvalidRunTransition:
            state = wait_for_kill(conn, run_key)
            if state == "abandoned":
                finish_abandoned_kill(conn, run_key)
            if state == "released" or (state == "free" and not retried_without_kill):
                retried_without_kill = state == "free"
                attempt = again or change
                continue
            raise


def record_test_result(
    conn: psycopg.Connection,
    run_key: str,
    test_case_id: str,
    result: str,
    *,
    actual_outcome: str | None = None,
    duration_seconds: float | None = None,
    steps: list[dict[str, Any]] | None = None,
) -> None:
    """Record how one of a running run's test cases turned out.

    result is pass, fail, error or not_run; EVALUATION_RESULTS converts the
    Evaluation Framework's PASS, FAIL and INTERRUPTED. actual_outcome is what was
    observed and duration_seconds how long the test case took; leave either as
    None if it wasn't measured. steps is how each of its steps turned out, in
    order, as the step executor saves them (2.6.4): [] for a test case with no
    steps, None when they weren't recorded. Recording a test case again replaces
    its result, so a retried test case shows how it last turned out. Once the run
    has finished, its results can't change.

    Once an operator has claimed a kill of the run (claim_kill), results are
    refused too, so a step cut short by the kill's teardown isn't recorded as how
    the target behaved: the test case is left pending, and the kill records it as
    not run.
    """
    if result not in TEST_CASE_RESULTS:
        raise ValueError(f"{result!r} is not a test case result; use one of {sorted(TEST_CASE_RESULTS)}")

    with conn.transaction():
        updated = conn.execute(
            """
            UPDATE ocmer.execution_test_results r
            SET result = %s, actual_outcome = %s, duration_seconds = %s, step_results = %s
            FROM ocmer.scenario_executions e
            WHERE e.execution_id = r.execution_id AND e.run_key = %s AND e.status = 'running'
              AND e.killed_at IS NULL AND r.test_case_key = %s
            RETURNING r.test_case_key
            """,
            (
                result,
                actual_outcome,
                duration_seconds,
                None if steps is None else Jsonb(steps),
                run_key,
                test_case_id,
            ),
        ).fetchone()
        if updated is None:
            # Say which of the conditions failed.
            run = conn.execute(_KILL_RECORD, (run_key,)).fetchone()
            if run is None:
                raise RunNotFound(f"No run with run_key {run_key!r}")
            if run[0] != "running":
                raise InvalidRunTransition(
                    f"Run {run_key!r} is {run[0]}; test case results can only be recorded while it is running"
                )
            if run[2] is not None:
                raise InvalidRunTransition(
                    f"Run {run_key!r} is being killed; no more test case results can be recorded"
                )
            raise UnknownTestCase(f"Run {run_key!r} has no test case {test_case_id!r}")


def overall_result(conn: psycopg.Connection, run_key: str) -> str:
    """How a run turned out, from its test cases: passed if it has at least one and every one passed.

    Anything else is failed, including a test case that errored or never executed, so a run
    where nothing executed can't pass. This is the Evaluation Framework's rule (evaluate_run in
    evaluation/run_evaluation.py), applied to the results saved on the run.
    """
    with conn.transaction():
        total, passed = conn.execute(
            """
            SELECT count(*), count(*) FILTER (WHERE r.result = 'pass')
            FROM ocmer.scenario_executions e
            JOIN ocmer.execution_test_results r ON r.execution_id = e.execution_id
            WHERE e.run_key = %s
            """,
            (run_key,),
        ).fetchone()
    return "passed" if total and passed == total else "failed"


def pending_test_case_ids(conn: psycopg.Connection, run_key: str) -> list[str]:
    """The IDs of the run's test cases that have no result yet, in scenario order (5.14.3)."""
    with conn.transaction():
        rows = conn.execute(
            """
            SELECT r.test_case_key
            FROM ocmer.scenario_executions e
            JOIN ocmer.execution_test_results r ON r.execution_id = e.execution_id
            WHERE e.run_key = %s AND r.result = 'pending'
            ORDER BY r.execution_order
            """,
            (run_key,),
        ).fetchall()
    return [row[0] for row in rows]


def record_metrics(
    conn: psycopg.Connection,
    run_key: str,
    *,
    peak_cpu_percent: float | None = None,
    peak_memory_mb: float | None = None,
) -> None:
    """Record a run's peak resource use, for example from RunResourceMonitor.summary() (4.2).

    peak_cpu_percent is percent of one CPU core added up across the run's
    containers, so it can exceed 100, and peak_memory_mb is their combined
    memory in MB. A stored peak only goes up: a lower value or None leaves it as
    it is, so recording during the run or a partial measurement never erases a
    higher peak. Can be recorded after the run has finished, since monitoring
    stops at teardown.
    """
    for name, value in (("peak_cpu_percent", peak_cpu_percent), ("peak_memory_mb", peak_memory_mb)):
        # Written this way so NaN is rejected too.
        if value is not None and not value >= 0:
            raise ValueError(f"{name} must be 0 or more, not {value!r}")

    with conn.transaction():
        updated = conn.execute(
            """
            UPDATE ocmer.scenario_executions
            SET peak_cpu_percent = GREATEST(peak_cpu_percent, %s),
                peak_memory_mb = GREATEST(peak_memory_mb, %s)
            WHERE run_key = %s
            RETURNING run_key
            """,
            (peak_cpu_percent, peak_memory_mb, run_key),
        ).fetchone()
    if updated is None:
        raise RunNotFound(f"No run with run_key {run_key!r}")


def record_cleanup(conn: psycopg.Connection, run_key: str, status: str, error: str | None = None) -> None:
    """Record the cleanup check after the run's environment was torn down (1.4).

    status is verified when nothing was left behind (including a run whose
    environment was never created), or failed, with error saying what was left
    behind or why the check failed. Recording again replaces the earlier result,
    for example when a retried teardown succeeds.
    """
    if status not in CLEANUP_STATUSES:
        raise ValueError(f"{status!r} is not a cleanup status; use one of {sorted(CLEANUP_STATUSES)}")
    if status == "verified" and error is not None:
        raise ValueError("A verified cleanup has no error")
    if status == "failed" and not (error and error.strip()):
        raise ValueError("A failed cleanup needs an error saying what was left behind or why the check failed")

    with conn.transaction():
        updated = conn.execute(
            "UPDATE ocmer.scenario_executions SET cleanup_status = %s, cleanup_error = %s"
            " WHERE run_key = %s RETURNING run_key",
            (status, error, run_key),
        ).fetchone()
    if updated is None:
        raise RunNotFound(f"No run with run_key {run_key!r}")


# ---- Runs that get stuck (5.14.4)

# The first key of the lock whatever carries a run out holds on it (hold_run); the second is a hash
# of the run ID. Advisory locks with two keys never clash with the migrations' one-key lock.
RUN_LOCK_CLASS = 51404


def hold_run(conn: psycopg.Connection, run_key: str) -> None:
    """Hold the run's lock while carrying the run out, so others can tell it's still going (5.14.4).

    The lock is a PostgreSQL advisory lock, held by conn's session until let_go_of_run, or until
    conn closes, even when the process holding it dies. So a run whose lock is free (try_hold_run)
    has nothing carrying it out. If another session holds the lock, this waits for it.
    """
    with conn.transaction():
        conn.execute("SELECT pg_advisory_lock(%s::integer, hashtext(%s))", (RUN_LOCK_CLASS, run_key))


def try_hold_run(conn: psycopg.Connection, run_key: str) -> bool:
    """Hold the run's lock unless another session holds it, and say whether conn now holds it (5.14.4).

    False means something is still carrying the run out (hold_run). After True, let go with
    let_go_of_run.
    """
    with conn.transaction():
        return conn.execute(
            "SELECT pg_try_advisory_lock(%s::integer, hashtext(%s))", (RUN_LOCK_CLASS, run_key)
        ).fetchone()[0]


def let_go_of_run(conn: psycopg.Connection, run_key: str) -> None:
    """Let go of the run's lock that conn holds (hold_run, try_hold_run)."""
    with conn.transaction():
        conn.execute("SELECT pg_advisory_unlock(%s::integer, hashtext(%s))", (RUN_LOCK_CLASS, run_key))


def active_run_keys(conn: psycopg.Connection) -> list[str]:
    """The IDs of the pending and running runs, oldest first (5.14.4)."""
    with conn.transaction():
        rows = conn.execute(
            "SELECT run_key FROM ocmer.scenario_executions"
            " WHERE status IN ('pending', 'running') ORDER BY created_at, run_key"
        ).fetchall()
    return [row[0] for row in rows]


def overdue_run_keys(conn: psycopg.Connection, older_than_seconds: float) -> list[str]:
    """The IDs of the pending and running runs created more than this long ago, oldest first (5.14.4)."""
    with conn.transaction():
        rows = conn.execute(
            "SELECT run_key FROM ocmer.scenario_executions"
            " WHERE status IN ('pending', 'running') AND created_at < now() - make_interval(secs => %s)"
            " ORDER BY created_at, run_key",
            (older_than_seconds,),
        ).fetchall()
    return [row[0] for row in rows]

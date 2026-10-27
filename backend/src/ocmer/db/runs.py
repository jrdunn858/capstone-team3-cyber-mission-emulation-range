"""Create run records and move them through their statuses (2.4.4).

A run record (one row in ocmer.scenario_executions) is created with a unique
run ID *before* the target environment is provisioned, so every run can be
listed, opened and killed even if the environment never comes up:

    plan     -> create_run(...)      status pending
             -> environment starts    mark_run_started(...)
             -> run ends             finish_run(..., "passed"/"failed"/"error")
                or an operator kills it finish_run(..., "killed", killed_by=...)

Each function checks the status it expects, so a finished run can't be
restarted or updated a second time.

Creating a run also records a pending result for each of the scenario's test
cases, so the run shows every test case from the start. Finishing the run marks
the ones that never executed as not_run.
"""

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Mapping

import psycopg

from ocmer.api.schemas.scenarios import Scenario
from ocmer.db.scenarios import load_scenario, save_scenario
from ocmer.services.scenario_validation import validate_scenario

RUN_STATUSES = frozenset({"pending", "running", "passed", "failed", "killed", "error"})
FINISHED_STATUSES = frozenset({"passed", "failed", "killed", "error"})


class RunNotFound(LookupError):
    """No run record with this run_key."""


class InvalidRunTransition(ValueError):
    """The run isn't in a status that allows this change."""


@dataclass(frozen=True)
class NewRun:
    """The created run record. Keep the run_key: it's the ID everything uses."""

    execution_id: str
    run_key: str
    status: str


def create_run(conn: psycopg.Connection, plan_id: str, *, run_key: str | None = None) -> NewRun:
    """Create the run record for one scenario, in status pending.

    Call this *before* the environment is provisioned. The scenario's title,
    target template and environment settings are copied onto the run, so an
    old run still shows what it ran with even if the scenario changes later.
    Each test case is copied too, as a pending result with its ID, order, action
    and expected outcome. The run and its results are saved in one transaction.
    """
    with conn.transaction():
        plan = conn.execute(
            """
            SELECT p.title, t.template_key, c.settings
            FROM ocmer.test_plans p
            JOIN ocmer.environment_configurations c ON c.config_id = p.config_id
            JOIN ocmer.target_templates t ON t.template_id = c.template_id
            WHERE p.plan_id = %s
            """,
            (plan_id,),
        ).fetchone()
        if plan is None:
            raise RunNotFound(f"No test plan with plan_id {plan_id!r}; save the scenario first")
        title, template_key, environment_settings = plan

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


def mark_run_started(conn: psycopg.Connection, run_key: str) -> None:
    """Move a pending run to running and stamp its start time.

    The Testing Center calls this once the environment is up and it is about
    to execute the first test case.
    """
    updated = conn.execute(
        """
        UPDATE ocmer.scenario_executions
        SET status = 'running', started_at = now()
        WHERE run_key = %s AND status = 'pending'
        RETURNING run_key
        """,
        (run_key,),
    ).fetchone()
    if updated is None:
        raise InvalidRunTransition(
            f"Run {run_key!r} is not pending, so it can't be started. "
            "(It may not exist, or may already be running or finished.)"
        )


def finish_run(
    conn: psycopg.Connection,
    run_key: str,
    status: str,
    *,
    killed_by: str | None = None,
    kill_reason: str | None = None,
) -> None:
    """Record the end of a run: passed, failed, error, or killed by an operator.

    Only pending or running runs can be finished. The run's end time is
    stamped here, so a killed run keeps who killed it and why alongside the
    results recorded up to that point. Test cases that never executed are
    marked not_run, so a finished run has no pending test cases.
    """
    if status not in FINISHED_STATUSES:
        raise ValueError(f"{status!r} is not a finished status; use one of {sorted(FINISHED_STATUSES)}")

    with conn.transaction():
        updated = conn.execute(
            """
            UPDATE ocmer.scenario_executions
            SET status = %s,
                completed_at = COALESCE(completed_at, now()),
                killed_by = CASE WHEN %s THEN %s ELSE killed_by END,
                killed_at = CASE WHEN %s THEN now() ELSE killed_at END,
                kill_reason = CASE WHEN %s THEN %s ELSE kill_reason END
            WHERE run_key = %s AND status IN ('pending', 'running')
            RETURNING execution_id
            """,
            (status, status == "killed", killed_by, status == "killed", status == "killed", kill_reason, run_key),
        ).fetchone()
        if updated is None:
            raise InvalidRunTransition(
                f"Run {run_key!r} is not pending or running, so it can't be finished. "
                "(It may not exist, or may already be finished.)"
            )

        # Whatever hasn't executed was skipped because the run ended first (a kill, an error, ...).
        conn.execute(
            "UPDATE ocmer.execution_test_results SET result = 'not_run'"
            " WHERE execution_id = %s AND result = 'pending'",
            (updated[0],),
        )

"""Save a scenario file into the database, read it back, list and delete it (2.3.2, 2.4.2, 2.4.3, 2.4.5, 2.6.1, 5.5.5).

A scenario file maps onto the spec's tables like this:
  scenario            -> one row in test_plans (scenario_id is saved as scenario_key)
  target_template     -> looked up in target_templates by template_key
  environment_config  -> an environment_configurations row (in its settings column)
  each test case      -> a test_cases row, linked to the plan through test_plan_cases,
                         which also keeps the stable ID like "tc-01" and the order
  each step           -> a test_steps row under its test_cases row, ordered by step_number,
                         with command in payload_template, expected_exit_code in
                         expected_status_code, expected_output and timeout_seconds in
                         columns of their own (2.6.1), and run_in too (2.6.2)

The plan's approval_status says whether it can be run (ocmer.db.approvals, 5.5.1). Saving with
update_existing=True replaces a saved scenario's contents in place, so its run history stays
linked to the same plan (2.4.3). Changed contents haven't been reviewed, so an update never leaves
a plan more approved than it was. Only a scenario that has never been run can be deleted, so a
run's record always keeps the scenario it ran (5.5.5).
"""

import json

from typing import Any, Mapping
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

from ocmer.api.schemas.saved_scenarios import ScenarioSummary
from ocmer.api.schemas.scenarios import Scenario
from ocmer.db.approvals import PlanAlreadyDecided, PlanNotFound
from ocmer.services.scenario_validation import UnknownTargetTemplate, validate_scenario


class ScenarioAlreadyExists(ValueError):
    """A test plan with this scenario_id or scenario_name is already saved."""


class ScenarioHasRuns(ValueError):
    """The scenario has been run, so it can't be deleted: its runs' records point at it."""

    def __init__(self, scenario_id: str, run_count: int) -> None:
        self.scenario_id = scenario_id
        self.run_count = run_count
        runs = "1 run" if run_count == 1 else f"{run_count} runs"
        super().__init__(f"Scenario {scenario_id} has {runs}, so it can't be deleted")


# A scenario is saved ready to run, or waiting for a person to approve it. Only
# ocmer.db.approvals.decide_plan rejects one, since a rejection records who and why.
SAVED_APPROVAL_STATUSES = frozenset({"approved", "pending_approval"})

# A null approval_status lists every scenario; otherwise only those with that status (5.5.5).
_LIST_SCENARIOS = """
SELECT p.scenario_key AS scenario_id, p.title AS scenario_name,
       t.template_key AS target_template, p.approval_status,
       (SELECT count(*) FROM ocmer.scenario_executions e WHERE e.plan_id = p.plan_id) AS run_count
FROM ocmer.test_plans p
JOIN ocmer.environment_configurations c ON c.config_id = p.config_id
JOIN ocmer.target_templates t ON t.template_id = c.template_id
WHERE %(approval_status)s::text IS NULL OR p.approval_status = %(approval_status)s
ORDER BY p.created_at ASC, p.scenario_key ASC
"""


def _remove_plan_test_cases(conn: psycopg.Connection, plan_id: Any) -> None:
    """Delete a plan's test_plan_cases links and their underlying test_cases rows."""
    # Delete the plan's links first and use the returned IDs to remove the test_cases rows.
    conn.execute(
        """
        WITH removed AS (
            DELETE FROM ocmer.test_plan_cases
            WHERE plan_id = %s
            RETURNING test_case_id
        )
        DELETE FROM ocmer.test_cases
        WHERE test_case_id IN (SELECT test_case_id FROM removed)
        """,
        (plan_id,),
    )


def save_scenario(
    conn: psycopg.Connection,
    scenario: Scenario | Mapping[str, Any] | str | bytes | Path,
    *,
    approval_status: str = "approved",
    update_existing: bool = False,
) -> str:
    """Save the scenario and return its plan_id.

    The scenario is validated through the shared scenario validator (2.2.1)
    before anything touches the database. Everything happens in one transaction,
    so if validation or any database write fails, nothing is saved.

    A scenario a person wrote is saved approved, so it can be run. Save an
    AI-drafted one with approval_status="pending_approval" (2.5.2): it can't be
    run until someone approves it (5.5.1).

    A scenario_id that is already saved raises ScenarioAlreadyExists, unless
    update_existing is True: then its plan, configuration and test cases are
    replaced in place (2.4.3). The update clears any earlier decision, since it
    was about the old contents. A plan waiting for approval keeps waiting, an
    approved one takes approval_status, and a rejected one raises
    PlanAlreadyDecided. A scenario_name used by another scenario_id always raises
    ScenarioAlreadyExists, so two scenarios are never merged.
    """
    if approval_status not in SAVED_APPROVAL_STATUSES:
        raise ValueError(
            f"approval_status must be one of {sorted(SAVED_APPROVAL_STATUSES)}, not {approval_status!r}"
        )
    scenario = validate_scenario(scenario)
    with conn.transaction():
        row = conn.execute(
            "SELECT template_id FROM ocmer.target_templates WHERE template_key = %s",
            (scenario.target_template,),
        ).fetchone()
        if row is None:
            raise UnknownTargetTemplate(f"Target template {scenario.target_template!r} does not exist")
        template_id = row[0]

        # Link to the vulnerability catalog only if the id is already a known vuln_code.
        vuln = scenario.vulnerability
        vulnerability_id = None
        if vuln.id is not None:
            found = conn.execute(
                "SELECT vulnerability_id FROM ocmer.vulnerabilities WHERE vuln_code = %s", (vuln.id,)
            ).fetchone()
            vulnerability_id = found[0] if found else None

        # Locked so a decision or another save can't change the plan between this check and the update.
        matches = conn.execute(
            """
            SELECT plan_id, config_id, scenario_key, approval_status
            FROM ocmer.test_plans
            WHERE scenario_key = %s OR title = %s
            FOR UPDATE
            """,
            (scenario.scenario_id, scenario.scenario_name),
        ).fetchall()
        existing = next((match for match in matches if match[2] == scenario.scenario_id), None)
        for match in matches:
            if match[2] != scenario.scenario_id:
                raise ScenarioAlreadyExists(
                    f"Scenario name {scenario.scenario_name!r} is already used by {match[2]!r}"
                )
        if existing is not None and not update_existing:
            raise ScenarioAlreadyExists(f"Scenario {scenario.scenario_id!r} is already saved")

        config_name = f"{scenario.scenario_id} config"
        settings_json = json.dumps(scenario.environment_config)

        if existing is not None:
            plan_id, config_id, _, current_status = existing
            if current_status == "rejected":
                raise PlanAlreadyDecided(f"Scenario {scenario.scenario_id} was rejected, so it can't be changed")
            new_status = "pending_approval" if "pending_approval" in (current_status, approval_status) else "approved"
            conn.execute(
                """
                UPDATE ocmer.environment_configurations
                SET template_id = %s,
                    config_name = %s,
                    settings = %s
                WHERE config_id = %s
                """,
                (template_id, config_name, settings_json, config_id),
            )
            conn.execute(
                """
                UPDATE ocmer.test_plans
                SET title = %s,
                    description = %s,
                    scenario_format_version = %s,
                    vulnerability_id = %s,
                    vulnerability_code = %s,
                    vulnerability_name = %s,
                    vulnerability_version = %s,
                    approval_status = %s,
                    approval_decided_by = NULL,
                    approval_decided_at = NULL,
                    approval_reason = NULL
                WHERE plan_id = %s
                """,
                (
                    scenario.scenario_name,
                    scenario.description,
                    scenario.scenario_format_version,
                    vulnerability_id,
                    vuln.id,
                    vuln.name,
                    vuln.version,
                    new_status,
                    plan_id,
                ),
            )
            _remove_plan_test_cases(conn, plan_id)
        else:
            # Each scenario gets its own configuration, named after the scenario.
            config_id = conn.execute(
                """
                INSERT INTO ocmer.environment_configurations (template_id, config_name, settings)
                VALUES (%s, %s, %s)
                RETURNING config_id
                """,
                (template_id, config_name, settings_json),
            ).fetchone()[0]

            try:
                plan_id = conn.execute(
                    """
                    INSERT INTO ocmer.test_plans (
                        scenario_key, config_id, title, description, scenario_format_version,
                        vulnerability_id, vulnerability_code, vulnerability_name, vulnerability_version,
                        approval_status
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    RETURNING plan_id
                    """,
                    (
                        scenario.scenario_id,
                        config_id,
                        scenario.scenario_name,
                        scenario.description,
                        scenario.scenario_format_version,
                        vulnerability_id,
                        vuln.id,
                        vuln.name,
                        vuln.version,
                        approval_status,
                    ),
                ).fetchone()[0]
            except psycopg.errors.UniqueViolation as exc:
                raise ScenarioAlreadyExists(f"Scenario {scenario.scenario_id!r} is already saved") from exc

        # Test cases are saved in file order; execution_order starts at 1.
        for order, case in enumerate(scenario.test_cases, start=1):
            test_case_id = conn.execute(
                """
                INSERT INTO ocmer.test_cases (vulnerability_id, name, objective, expected_outcome_detail)
                VALUES (%s, %s, %s, %s)
                RETURNING test_case_id
                """,
                # The file has no separate name, so the stable ID doubles as one.
                (vulnerability_id, case.test_case_id, case.action, case.expected_outcome),
            ).fetchone()[0]
            conn.execute(
                """
                INSERT INTO ocmer.test_plan_cases (plan_id, test_case_id, test_case_key, execution_order)
                VALUES (%s, %s, %s, %s)
                """,
                (plan_id, test_case_id, case.test_case_id, order),
            )
            for step_number, step in enumerate(case.steps or (), start=1):
                conn.execute(
                    """
                    INSERT INTO ocmer.test_steps (
                        test_case_id, step_number, action_type, payload_template,
                        expected_status_code, expected_output, timeout_seconds, run_in
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        test_case_id,
                        step_number,
                        step.action_type,
                        step.command,
                        step.expected_exit_code,
                        step.expected_output,
                        step.timeout_seconds,
                        step.run_in,
                    ),
                )

    return str(plan_id)


def load_scenario(conn: psycopg.Connection, scenario_key: str) -> Scenario | None:
    """Rebuild the scenario file from the database by ID or name, or return None if it isn't saved."""
    plan = conn.execute(
        """
        SELECT p.plan_id, p.scenario_key, p.scenario_format_version, p.title, p.description, t.template_key,
               p.vulnerability_code, p.vulnerability_name, p.vulnerability_version, c.settings
        FROM ocmer.test_plans p
        JOIN ocmer.environment_configurations c ON c.config_id = p.config_id
        JOIN ocmer.target_templates t ON t.template_id = c.template_id
        WHERE p.scenario_key = %s OR p.title = %s
        ORDER BY (p.scenario_key = %s) DESC, p.created_at ASC
        LIMIT 1
        """,
        (scenario_key, scenario_key, scenario_key),
    ).fetchone()
    if plan is None:
        return None
    (
        plan_id,
        stored_scenario_key,
        version,
        title,
        description,
        template_key,
        vuln_code,
        vuln_name,
        vuln_version,
        settings,
    ) = plan

    cases = conn.execute(
        """
        SELECT pc.test_case_key, tc.objective, tc.expected_outcome_detail
        FROM ocmer.test_plan_cases pc
        JOIN ocmer.test_cases tc ON tc.test_case_id = pc.test_case_id
        WHERE pc.plan_id = %s
        ORDER BY pc.execution_order
        """,
        (plan_id,),
    ).fetchall()

    step_rows = conn.execute(
        """
        SELECT pc.test_case_key, ts.action_type, ts.payload_template,
               ts.expected_status_code, ts.expected_output, ts.timeout_seconds, ts.run_in
        FROM ocmer.test_plan_cases pc
        JOIN ocmer.test_steps ts ON ts.test_case_id = pc.test_case_id
        WHERE pc.plan_id = %s
        ORDER BY pc.execution_order, ts.step_number
        """,
        (plan_id,),
    ).fetchall()
    steps_by_case: dict[str, list[dict[str, Any]]] = {}
    for case_key, action_type, command, expected_exit_code, expected_output, timeout_seconds, run_in in step_rows:
        step_data: dict[str, Any] = {
            "action_type": action_type,
            "command": command,
            "expected_exit_code": expected_exit_code,
        }
        if expected_output is not None:
            step_data["expected_output"] = expected_output
        if timeout_seconds is not None:
            step_data["timeout_seconds"] = timeout_seconds
        if run_in is not None:
            step_data["run_in"] = run_in
        steps_by_case.setdefault(case_key, []).append(step_data)

    # Leave out optional fields that were never set, so the result matches the original file.
    vulnerability = {"name": vuln_name, "version": vuln_version}
    if vuln_code is not None:
        vulnerability["id"] = vuln_code
    test_cases: list[dict[str, Any]] = []
    for key, action, expected in cases:
        case_data: dict[str, Any] = {
            "test_case_id": key,
            "action": action,
            "expected_outcome": expected,
        }
        if key in steps_by_case:
            case_data["steps"] = steps_by_case[key]
        test_cases.append(case_data)
    data = {
        "scenario_format_version": version,
        "scenario_id": stored_scenario_key,
        "scenario_name": title,
        "target_template": template_key,
        "vulnerability": vulnerability,
        "environment_config": settings,
        "test_cases": test_cases,
    }
    if description is not None:
        data["description"] = description
    return validate_scenario(data)


def list_scenarios(conn: psycopg.Connection) -> list[Scenario]:
    """Return all saved scenarios ordered by creation time (oldest first)."""
    rows = conn.execute(
        "SELECT scenario_key FROM ocmer.test_plans ORDER BY created_at ASC, scenario_key ASC"
    ).fetchall()
    scenarios: list[Scenario] = []
    for (scenario_key,) in rows:
        loaded = load_scenario(conn, scenario_key)
        if loaded is not None:
            scenarios.append(loaded)
    return scenarios


def list_saved_scenarios(conn: psycopg.Connection, approval_status: str | None = None) -> list[ScenarioSummary]:
    """Return a summary of every saved scenario, oldest first, with how many runs each has had (2.3.2, 5.5.5).

    Pass an approval_status (pending_approval, approved or rejected) to list only those scenarios.
    """
    with conn.cursor(row_factory=dict_row) as cursor:
        rows = cursor.execute(_LIST_SCENARIOS, {"approval_status": approval_status})
        return [ScenarioSummary.model_validate(row) for row in rows]


def delete_scenario(conn: psycopg.Connection, scenario_id: str) -> None:
    """Delete a saved scenario that has never been run, with its test cases and configuration (5.5.5).

    Whatever its approval status, so a rejected draft's scenario_id can be saved again. Looks the
    scenario up by its scenario_id only. Raises PlanNotFound for an unknown ID, and ScenarioHasRuns if
    it has runs, in which case nothing is deleted. Everything happens in one transaction.

    save_scenario gives every scenario its own test cases and configuration, so deleting them never
    touches another scenario. The configuration is kept anyway if another plan uses it, since
    deleting it would delete that plan too.
    """
    with conn.transaction():
        # Locked so a save, a decision or a new run can't change the plan until it's gone.
        row = conn.execute(
            "SELECT plan_id, config_id FROM ocmer.test_plans WHERE scenario_key = %s FOR UPDATE",
            (scenario_id,),
        ).fetchone()
        if row is None:
            raise PlanNotFound(f"Scenario {scenario_id} not found")
        plan_id, config_id = row
        (run_count,) = conn.execute(
            "SELECT count(*) FROM ocmer.scenario_executions WHERE plan_id = %s", (plan_id,)
        ).fetchone()
        if run_count:
            raise ScenarioHasRuns(scenario_id, run_count)
        _remove_plan_test_cases(conn, plan_id)
        conn.execute("DELETE FROM ocmer.test_plans WHERE plan_id = %s", (plan_id,))
        conn.execute(
            """
            DELETE FROM ocmer.environment_configurations c
            WHERE c.config_id = %s
              AND NOT EXISTS (SELECT 1 FROM ocmer.test_plans p WHERE p.config_id = c.config_id)
            """,
            (config_id,),
        )



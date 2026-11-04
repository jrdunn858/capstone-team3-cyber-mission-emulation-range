"""Save a scenario file into the database and read it back (2.4.2, 2.4.3).

A scenario file maps onto the spec's tables like this:
  scenario            -> one row in test_plans (scenario_id is saved as scenario_key)
  target_template     -> looked up in target_templates by template_key
  environment_config  -> an environment_configurations row (in its settings column)
  each test case      -> a test_cases row, linked to the plan through test_plan_cases,
                         which also keeps the stable ID like "tc-01" and the order

The plan's approval_status says whether it can be run (ocmer.db.approvals, 5.5.1).
When a scenario with the same scenario_id or scenario_name already exists, saving
updates the existing plan, configuration and test cases in place rather than
duplicating them (2.4.3).
"""

import json

from typing import Any, Mapping
from pathlib import Path

import psycopg

from ocmer.api.schemas.scenarios import Scenario
from ocmer.services.scenario_validation import UnknownTargetTemplate, validate_scenario


class ScenarioAlreadyExists(ValueError):
    """A test plan with this scenario_id is already saved."""


# A scenario is saved ready to run, or waiting for a person to approve it. Only
# ocmer.db.approvals.decide_plan rejects one, since a rejection records who and why.
SAVED_APPROVAL_STATUSES = frozenset({"approved", "pending_approval"})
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
) -> str:
    """Insert or update the scenario and return its plan_id (2.4.3).

    The scenario is validated through the shared scenario validator (2.2.1)
    before anything touches the database. Everything happens in one transaction,
    so if validation or any insert fails, nothing is saved.

    A scenario a person wrote is saved approved, so it can be run. Save an
    AI-drafted one with approval_status="pending_approval" (2.5.2): it can't be
    run until someone approves it (5.5.1).
    so if validation or any database write fails, nothing is saved.

    When a scenario with the same ``scenario_id`` or ``scenario_name`` already
    exists in ``ocmer.test_plans``, its plan row, environment configuration and
    test cases are updated in place instead of creating duplicates.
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

        # Check whether a scenario with this ID or name already exists so we update rather than duplicate.
        existing_rows = conn.execute(
            """
            SELECT plan_id, config_id
            FROM ocmer.test_plans
            WHERE scenario_key = %s OR title = %s
            ORDER BY (scenario_key = %s) DESC, created_at ASC
            """,
            (scenario.scenario_id, scenario.scenario_name, scenario.scenario_id),
        ).fetchall()

        config_name = f"{scenario.scenario_id} config"
        settings_json = json.dumps(scenario.environment_config)

        if existing_rows:
            plan_id, config_id = existing_rows[0]
            # If separate rows matched by ID and by name, remove the extra duplicate plan before updating.
            for extra_plan_id, extra_config_id in existing_rows[1:]:
                _remove_plan_test_cases(conn, extra_plan_id)
                conn.execute(
                    "DELETE FROM ocmer.environment_configurations WHERE config_id = %s",
                    (extra_config_id,),
                )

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
                SET scenario_key = %s,
                    title = %s,
                    description = %s,
                    scenario_format_version = %s,
                    vulnerability_id = %s,
                    vulnerability_code = %s,
                    vulnerability_name = %s,
                    vulnerability_version = %s
                WHERE plan_id = %s
                """,
                (
                    scenario.scenario_id,
                    scenario.scenario_name,
                    scenario.description,
                    scenario.scenario_format_version,
                    vulnerability_id,
                    vuln.id,
                    vuln.name,
                    vuln.version,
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
    if isinstance(settings, str):
        settings = json.loads(settings)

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

    # Leave out optional fields that were never set, so the result matches the original file.
    vulnerability = {"name": vuln_name, "version": vuln_version}
    if vuln_code is not None:
        vulnerability["id"] = vuln_code
    data = {
        "scenario_format_version": version,
        "scenario_id": stored_scenario_key,
        "scenario_name": title,
        "target_template": template_key,
        "vulnerability": vulnerability,
        "environment_config": settings,
        "test_cases": [
            {"test_case_id": key, "action": action, "expected_outcome": expected}
            for key, action, expected in cases
        ],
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

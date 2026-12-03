"""Table rules from the Shared Scenario Schema spec, plus the OCMER additions.

Needs a running PostgreSQL (see README). Skipped if it can't connect.
"""

import re

import pytest
from psycopg import errors

from conftest import rejects
# Imported as a module, because pytest tries to collect any imported class whose
# name starts with "Test" (like TestCaseOutcome) as a test.
from ocmer.api.schemas import runs
from ocmer.api.schemas.scenarios import Scenario
from ocmer.db.scenarios import save_scenario


def one(conn, sql, params=()):
    return conn.execute(sql, params).fetchone()[0]


@pytest.fixture
def ids(conn, example_data):
    """Save the example scenario plus a component and a run, and return their IDs."""
    plan_id = save_scenario(conn, Scenario.model_validate(example_data))
    template_id = one(conn, "SELECT template_id FROM ocmer.target_templates WHERE template_key = 'linux-basic'")
    config_id = one(conn, "SELECT config_id FROM ocmer.test_plans WHERE plan_id = %s", (plan_id,))
    component_id = one(
        conn,
        "INSERT INTO ocmer.target_components (component_name, component_type, image_uri)"
        " VALUES ('web', 'Web_Server', 'ocmer-linux-target:latest') RETURNING component_id",
    )
    execution_id = one(
        conn,
        "INSERT INTO ocmer.scenario_executions (run_key, plan_id, scenario_title_snapshot, template_key_snapshot)"
        " VALUES ('run-0001', %s, 'SSH check', 'linux-basic') RETURNING execution_id",
        (plan_id,),
    )
    return {"plan": plan_id, "template": template_id, "config": config_id,
            "component": component_id, "execution": execution_id}


def test_spec_tables_all_exist(conn):
    tables = {row[0] for row in conn.execute(
        "SELECT table_name FROM information_schema.tables WHERE table_schema = 'ocmer'"
    )}
    spec_tables = {
        "target_templates", "target_components", "template_component_mappings",
        "environment_configurations", "config_env_variables", "config_network_rules",
        "vulnerabilities", "cve_mappings", "target_vulnerability_bindings",
        "test_cases", "test_steps", "test_plans", "test_plan_cases",
        "scenario_executions", "execution_telemetry_logs", "evaluation_metrics",
    }
    assert spec_tables <= tables
    # The only tables that aren't in the spec: run results, and the migration tracker.
    assert tables - spec_tables == {"execution_test_results", "schema_migrations"}


def test_option_lists_are_enforced(conn, ids):
    rejects(conn, "UPDATE ocmer.target_templates SET architecture_type = 'VM' WHERE template_id = %s",
            (ids["template"],))
    rejects(conn, "UPDATE ocmer.environment_configurations SET background_traffic_level = 'Max'"
                  " WHERE config_id = %s", (ids["config"],))
    rejects(conn, "UPDATE ocmer.test_plans SET guardrail_policy_verdict = 'Maybe' WHERE plan_id = %s",
            (ids["plan"],))
    rejects(conn, "INSERT INTO ocmer.vulnerabilities (vuln_code, title, severity, vulnerability_type)"
                  " VALUES ('V-1', 'x', 'Extreme', 'RCE')")


def test_number_ranges_are_enforced(conn, ids):
    rejects(conn, "INSERT INTO ocmer.config_network_rules (config_id, port) VALUES (%s, 70000)", (ids["config"],))
    vuln_id = one(conn, "INSERT INTO ocmer.vulnerabilities (vuln_code, title, severity, vulnerability_type)"
                        " VALUES ('V-1', 'x', 'High', 'RCE') RETURNING vulnerability_id")
    rejects(conn, "INSERT INTO ocmer.cve_mappings (vulnerability_id, cve_id, cvss_score)"
                  " VALUES (%s, 'CVE-1', 11)", (vuln_id,))
    rejects(conn, "INSERT INTO ocmer.evaluation_metrics (execution_id, execution_success, operational_timing_ms,"
                  " recovery_time_sec, repeatability_score) VALUES (%s, true, 1, 1, 1.5)", (ids["execution"],))


def test_template_component_wiring_must_be_unique(conn, ids):
    insert = ("INSERT INTO ocmer.template_component_mappings"
              " (template_id, component_id, instance_label, internal_ip_address) VALUES (%s, %s, %s, %s)")
    conn.execute(insert, (ids["template"], ids["component"], "web_01", "10.0.0.5"))
    rejects(conn, insert, (ids["template"], ids["component"], "web_01", "10.0.0.6"), errors.UniqueViolation)
    rejects(conn, insert, (ids["template"], ids["component"], "web_02", "10.0.0.5"), errors.UniqueViolation)
    # The component is in use, so it can't be deleted (RESTRICT; PostgreSQL reports RestrictViolation or ForeignKeyViolation depending on version).
    rejects(conn, "DELETE FROM ocmer.target_components WHERE component_id = %s", (ids["component"],),
            (errors.ForeignKeyViolation, errors.RestrictViolation))


def test_unapproved_ai_config_cannot_be_used_by_a_plan(conn, ids):
    ai_config = one(conn, "INSERT INTO ocmer.environment_configurations (template_id, config_name,"
                          " is_ai_generated, guardrail_approval_status)"
                          " VALUES (%s, 'AI variant', true, 'Pending') RETURNING config_id", (ids["template"],))
    insert_plan = "INSERT INTO ocmer.test_plans (scenario_key, config_id, title) VALUES (%s, %s, 'AI plan')"
    rejects(conn, insert_plan, ("scn-ai", ai_config), errors.CheckViolation)
    # Once a person approves it, the plan is allowed.
    conn.execute("UPDATE ocmer.environment_configurations SET guardrail_approval_status = 'Approved'"
                 " WHERE config_id = %s", (ai_config,))
    conn.execute(insert_plan, ("scn-ai", ai_config))


def allowed_values(conn, constraint):
    """Read the list of values out of a CHECK (column IN (...)) constraint."""
    definition = one(conn, "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = %s", (constraint,))
    return set(re.findall(r"'([^']+)'", definition))


def test_run_statuses_match_the_dashboard(conn):
    assert allowed_values(conn, "scenario_executions_status_valid") == {s.value for s in runs.RunStatus}
    assert allowed_values(conn, "execution_test_results_result_valid") == {o.value for o in runs.TestCaseOutcome}
    assert allowed_values(conn, "scenario_executions_cleanup_valid") == {c.value for c in runs.CleanupStatus}


def test_new_run_starts_pending_and_takes_every_dashboard_status(conn, ids):
    assert one(conn, "SELECT status FROM ocmer.scenario_executions WHERE execution_id = %s",
               (ids["execution"],)) == "pending"
    for status in runs.RunStatus:
        conn.execute("UPDATE ocmer.scenario_executions SET status = %s WHERE execution_id = %s",
                     (status.value, ids["execution"]))
    # The spec's old statuses are no longer allowed.
    rejects(conn, "UPDATE ocmer.scenario_executions SET status = 'Queued' WHERE execution_id = %s",
            (ids["execution"],))


def test_scenario_links_to_a_catalog_vulnerability(conn, example_data):
    # When the scenario's vulnerability.id is already in the catalog, the plan and
    # its test cases point at that row.
    vuln_id = one(conn, "INSERT INTO ocmer.vulnerabilities (vuln_code, title, severity, vulnerability_type,"
                        " mitre_attack_id) VALUES ('OCMER-SSH-001', 'SSH password auth', 'High', 'Auth_Bypass',"
                        " 'T1110') RETURNING vulnerability_id")
    conn.execute("INSERT INTO ocmer.cve_mappings (vulnerability_id, cve_id, cvss_score)"
                 " VALUES (%s, 'CVE-2023-38408', 9.8)", (vuln_id,))
    plan_id = save_scenario(conn, Scenario.model_validate(example_data))
    assert one(conn, "SELECT vulnerability_id FROM ocmer.test_plans WHERE plan_id = %s", (plan_id,)) == vuln_id
    linked_cases = one(conn, "SELECT count(*) FROM ocmer.test_plan_cases pc JOIN ocmer.test_cases tc"
                             " ON tc.test_case_id = pc.test_case_id WHERE pc.plan_id = %s"
                             " AND tc.vulnerability_id = %s", (plan_id, vuln_id))
    assert linked_cases == 2
    # Deleting the catalog entry unlinks the plan but keeps what the file said.
    conn.execute("DELETE FROM ocmer.vulnerabilities WHERE vulnerability_id = %s", (vuln_id,))
    row = conn.execute("SELECT vulnerability_id, vulnerability_code FROM ocmer.test_plans WHERE plan_id = %s",
                       (plan_id,)).fetchone()
    assert row == (None, "OCMER-SSH-001")
    assert one(conn, "SELECT count(*) FROM ocmer.cve_mappings") == 0


def test_plan_with_runs_cannot_be_deleted(conn, ids):
    rejects(conn, "DELETE FROM ocmer.test_plans WHERE plan_id = %s", (ids["plan"],),
            (errors.ForeignKeyViolation, errors.RestrictViolation))


def test_run_ids_follow_the_range_id_rule(conn, ids):
    # A run's environment is the range named after its run ID, so run IDs use the range
    # ID rule (migration 0004). The fixture's "run-0001" already passed it.
    for run_key in ("RUN-001", "run.1", "-run"):
        rejects(conn, "INSERT INTO ocmer.scenario_executions (run_key, plan_id, scenario_title_snapshot,"
                      " template_key_snapshot) VALUES (%s, %s, 'SSH check', 'linux-basic')",
                (run_key, ids["plan"]), errors.CheckViolation)


def test_run_results_follow_the_dashboard_rules(conn, ids):
    # Copy the plan's test cases into the run as pending results, like run creation will.
    conn.execute(
        "INSERT INTO ocmer.execution_test_results"
        " (execution_id, test_case_key, execution_order, action, expected_outcome)"
        " SELECT %s, pc.test_case_key, pc.execution_order, tc.objective, tc.expected_outcome_detail"
        " FROM ocmer.test_plan_cases pc JOIN ocmer.test_cases tc ON tc.test_case_id = pc.test_case_id"
        " WHERE pc.plan_id = %s",
        (ids["execution"], ids["plan"]),
    )
    assert one(conn, "SELECT count(*) FROM ocmer.execution_test_results WHERE result = 'pending'") == 2
    rejects(conn, "UPDATE ocmer.execution_test_results SET result = 'passed' WHERE test_case_key = 'tc-01'")
    rejects(conn, "UPDATE ocmer.scenario_executions SET killed_by = 'operator' WHERE execution_id = %s",
            (ids["execution"],))
    # Peak CPU is percent of one core added up across containers, so it can go above 100
    # (migration 0003), but not below zero.
    for peak in (150, 1200):
        conn.execute("UPDATE ocmer.scenario_executions SET peak_cpu_percent = %s WHERE execution_id = %s",
                     (peak, ids["execution"]))
        assert one(conn, "SELECT peak_cpu_percent FROM ocmer.scenario_executions WHERE execution_id = %s",
                   (ids["execution"],)) == peak
    rejects(conn, "UPDATE ocmer.scenario_executions SET peak_cpu_percent = -1 WHERE execution_id = %s",
            (ids["execution"],))


def test_deleting_a_run_removes_its_logs_and_metrics(conn, ids):
    e = ids["execution"]
    conn.execute("INSERT INTO ocmer.execution_telemetry_logs (execution_id, event_type, test_case_key, log_data)"
                 " VALUES (%s, 'AttackerAction', 'tc-01', '{\"action\": \"port_scan\"}')", (e,))
    conn.execute("INSERT INTO ocmer.evaluation_metrics (execution_id, execution_success, operational_timing_ms,"
                 " recovery_time_sec) VALUES (%s, true, 1200, 5)", (e,))
    # Only one metrics row per run.
    rejects(conn, "INSERT INTO ocmer.evaluation_metrics (execution_id, execution_success, operational_timing_ms,"
                  " recovery_time_sec) VALUES (%s, false, 1, 1)", (e,), errors.UniqueViolation)
    conn.execute("DELETE FROM ocmer.scenario_executions WHERE execution_id = %s", (e,))
    left = one(conn, "SELECT (SELECT count(*) FROM ocmer.execution_telemetry_logs WHERE execution_id = %s)"
                     " + (SELECT count(*) FROM ocmer.evaluation_metrics WHERE execution_id = %s)", (e, e))
    assert left == 0


def test_an_ai_drafts_origin_is_all_or_nothing_and_generated_by_ai_follows_it(conn, ids):
    """Migration 0010 (3.7): a draft's mode, goal and model come together; only a template draft names a template."""
    plan = (ids["plan"],)
    update = "UPDATE ocmer.test_plans SET {} WHERE plan_id = %s"
    generated = "SELECT generated_by_ai FROM ocmer.test_plans WHERE plan_id = %s"
    assert one(conn, generated, plan) is False

    conn.execute(update.format("ai_draft_mode = 'write', ai_goal = 'Check the hostname', ai_model = 'llama3.2:3b'"), plan)
    assert one(conn, generated, plan) is True

    rejects(conn, update.format("ai_goal = NULL"), plan)
    rejects(conn, update.format("ai_model = NULL"), plan)
    rejects(conn, update.format("ai_template_id = 'linux-basic-os-check'"), plan)  # a written draft has no template
    rejects(conn, update.format("ai_draft_mode = 'guess'"), plan)
    rejects(conn, update.format("ai_goal = repeat('x', 1001)"), plan)
    rejects(conn, update.format("ai_goal = '   '"), plan)
    rejects(conn, update.format("ai_model = ' '"), plan)
    rejects(conn, update.format("generated_by_ai = FALSE"), plan, errors.GeneratedAlways)
    conn.execute(update.format("ai_draft_mode = 'template', ai_template_id = 'linux-basic-os-check'"), plan)
    rejects(conn, update.format("ai_draft_mode = NULL"), plan)  # a goal and a model, but no mode

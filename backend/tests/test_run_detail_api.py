"""GET /api/runs/{run_id} (5.3.1): one run with its measurements, cleanup result, kill record and
test case results.

Needs a running PostgreSQL (see README). Skipped if it can't connect.
"""

from datetime import UTC, datetime

import pytest

from ocmer.api.schemas.runs import RunDetail
from ocmer.api.schemas.scenarios import Scenario
from ocmer.db.runs import (
    create_run,
    finish_run,
    mark_run_started,
    record_cleanup,
    record_metrics,
    record_test_result,
)
from ocmer.db.scenarios import save_scenario

LEFT_BEHIND = "Network ocmer-run-0001-network was still present"


@pytest.fixture
def plan_id(conn, example_data):
    """The example scenario, saved as a test plan."""
    return save_scenario(conn, Scenario.model_validate(example_data))


def at(hour, minute=0):
    return datetime(2026, 10, 28, hour, minute, tzinfo=UTC)


def get_run(api_client, run_id="run-0001"):
    response = api_client.get(f"/api/runs/{run_id}")
    assert response.status_code == 200
    return response.json()


def test_an_unknown_run_is_a_404(api_client):
    response = api_client.get("/api/runs/run-unknown")

    assert response.status_code == 404
    assert response.json() == {"detail": "Run run-unknown not found"}


def test_a_new_run_has_every_field_and_all_its_test_cases(api_client, conn, plan_id, example_data):
    create_run(conn, plan_id, run_key="run-0001")

    run = get_run(api_client)

    assert run == {
        "run_id": "run-0001",
        "scenario_id": example_data["scenario_id"],
        "scenario_name": example_data["scenario_name"],
        "target_template": example_data["target_template"],
        "status": "pending",
        "started_at": None,
        "ended_at": None,
        "duration_seconds": None,
        "environment_config": example_data["environment_config"],
        "peak_cpu_percent": None,
        "peak_memory_mb": None,
        "cleanup_status": None,
        "cleanup_error": None,
        "killed_by": None,
        "killed_at": None,
        "kill_reason": None,
        "error_reason": None,
        "test_cases": [
            {
                "test_case_id": case["test_case_id"],
                "action": case["action"],
                "expected_outcome": case["expected_outcome"],
                "actual_outcome": None,
                "result": "pending",
                "duration_seconds": None,
                "steps": None,
            }
            for case in example_data["test_cases"]
        ],
    }
    RunDetail.model_validate(run)


def test_test_cases_are_in_scenario_order(api_client, conn, example_data):
    # The IDs run the opposite way to the scenario's order, so sorting by ID would be wrong.
    first, second = example_data["test_cases"]
    scenario = {
        **example_data,
        "test_cases": [{**first, "test_case_id": "tc-02"}, {**second, "test_case_id": "tc-01"}],
    }
    create_run(conn, save_scenario(conn, Scenario.model_validate(scenario)), run_key="run-0001")

    assert [case["test_case_id"] for case in get_run(api_client)["test_cases"]] == ["tc-02", "tc-01"]


def test_recorded_results_measurements_and_cleanup_are_shown(api_client, conn, plan_id):
    create_run(conn, plan_id, run_key="run-0001")
    mark_run_started(conn, "run-0001")
    record_test_result(
        conn, "run-0001", "tc-01", "pass", actual_outcome="The setting is enabled.", duration_seconds=1.25
    )
    record_test_result(conn, "run-0001", "tc-02", "fail", actual_outcome="Connection refused.", duration_seconds=30)
    record_metrics(conn, "run-0001", peak_cpu_percent=150.5, peak_memory_mb=412)
    finish_run(conn, "run-0001", "failed")
    record_cleanup(conn, "run-0001", "failed", LEFT_BEHIND)

    run = get_run(api_client)

    assert run["status"] == "failed"
    recorded = [(case["result"], case["actual_outcome"], case["duration_seconds"]) for case in run["test_cases"]]
    assert recorded == [
        ("pass", "The setting is enabled.", 1.25),
        ("fail", "Connection refused.", 30.0),
    ]
    assert (run["peak_cpu_percent"], run["peak_memory_mb"]) == (150.5, 412.0)  # CPU can be over 100
    assert (run["cleanup_status"], run["cleanup_error"]) == ("failed", LEFT_BEHIND)


def test_each_steps_saved_result_is_shown_and_a_test_case_not_yet_run_has_none(api_client, conn, plan_id):
    passed = {
        "number": 1, "command": "cat /etc/ocmer/config/target.conf", "run_in": "target", "result": "fail",
        "container": "ocmer-run-0001-linux-target-1", "exit_code": 0, "duration_seconds": 0.31,
        "summary": 'Failed: ended with exit code 0, but its output doesn\'t contain "profile=lab" (0.3 s).',
        "output": "profile=baseline", "errors": None,
    }
    skipped = {
        "number": 2, "command": "true", "run_in": "tool", "result": "not_run", "container": None,
        "exit_code": None, "duration_seconds": None, "summary": None, "output": None, "errors": None,
    }
    create_run(conn, plan_id, run_key="run-0001")
    mark_run_started(conn, "run-0001")
    record_test_result(conn, "run-0001", "tc-01", "fail", actual_outcome="Step 1 of 2 …", steps=[passed, skipped])

    run = get_run(api_client)

    assert [case["steps"] for case in run["test_cases"]] == [[passed, skipped], None]
    RunDetail.model_validate(run)


def test_a_test_case_with_no_steps_shows_an_empty_list(api_client, conn, plan_id):
    create_run(conn, plan_id, run_key="run-0001")
    mark_run_started(conn, "run-0001")
    record_test_result(conn, "run-0001", "tc-01", "not_run", actual_outcome="No steps, so it wasn't run.", steps=[])

    assert get_run(api_client)["test_cases"][0]["steps"] == []


def test_a_killed_run_shows_who_killed_it_and_what_did_not_run(api_client, conn, plan_id):
    create_run(conn, plan_id, run_key="run-0001")
    mark_run_started(conn, "run-0001")
    record_test_result(conn, "run-0001", "tc-01", "pass")
    finish_run(conn, "run-0001", "killed", killed_by="operator", kill_reason="Target CPU pinned at 100%")

    run = get_run(api_client)

    assert run["status"] == "killed"
    assert (run["killed_by"], run["kill_reason"]) == ("operator", "Target CPU pinned at 100%")
    assert run["killed_at"] == run["ended_at"]
    assert [case["result"] for case in run["test_cases"]] == ["pass", "not_run"]


def test_times_are_utc_whatever_the_database_time_zone(api_client, conn, plan_id):
    create_run(conn, plan_id, run_key="run-0001")
    finish_run(conn, "run-0001", "killed", killed_by="operator", kill_reason="not needed")
    conn.execute(
        "UPDATE ocmer.scenario_executions SET started_at = %s, completed_at = %s, killed_at = %s"
        " WHERE run_key = 'run-0001'",
        (at(10), at(10, 1), at(10, 1)),
    )
    conn.execute("SET TIME ZONE 'America/New_York'")

    run = get_run(api_client)

    assert (run["started_at"], run["ended_at"], run["killed_at"]) == (
        "2026-10-28T10:00:00Z",
        "2026-10-28T10:01:00Z",
        "2026-10-28T10:01:00Z",
    )
    assert run["duration_seconds"] == 60


def test_a_running_run_is_measured_to_now(api_client, conn, plan_id):
    create_run(conn, plan_id, run_key="run-0001")
    # Started 90 seconds ago by the database's clock, the clock the API measures running runs with.
    conn.execute(
        "UPDATE ocmer.scenario_executions SET status = 'running',"
        " started_at = clock_timestamp() - interval '90 seconds' WHERE run_key = 'run-0001'"
    )

    run = get_run(api_client)

    assert run["ended_at"] is None
    assert 90 <= run["duration_seconds"] < 150


def test_a_run_without_test_cases_has_an_empty_list(api_client, conn, plan_id):
    run = create_run(conn, plan_id, run_key="run-0001")
    conn.execute("DELETE FROM ocmer.execution_test_results WHERE execution_id = %s", (run.execution_id,))

    assert get_run(api_client)["test_cases"] == []


def test_settings_that_are_not_text_are_shown_as_text(api_client, conn, plan_id):
    create_run(conn, plan_id, run_key="run-0001")
    # Scenario files only have text values, but something else could write the run record directly.
    conn.execute(
        "UPDATE ocmer.scenario_executions SET environment_settings_snapshot ="
        """ '{"ssh_port": 22, "fail2ban": true, "os_version": "ubuntu-22.04"}' WHERE run_key = 'run-0001'"""
    )

    assert get_run(api_client)["environment_config"] == {
        "ssh_port": "22",
        "fail2ban": "true",
        "os_version": "ubuntu-22.04",
    }


def test_an_error_run_says_why(api_client, conn, plan_id):
    reason = "The environment couldn't be started: startup of range 'run-0001' failed"
    create_run(conn, plan_id, run_key="run-0001")
    finish_run(conn, "run-0001", "error", error_reason=reason)

    run = get_run(api_client)

    assert (run["status"], run["error_reason"]) == ("error", reason)

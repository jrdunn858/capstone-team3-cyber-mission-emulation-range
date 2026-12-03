"""Run records (2.4.4): created before the environment starts, unique ID, status updates,
and one result per test case. Also why a run ended as error (5.14.1).

Needs a running PostgreSQL (see README). Skipped if it can't connect.
"""

import shutil

import psycopg
import pytest

from conftest import rejects
from ocmer.api.schemas.scenarios import Scenario
from ocmer.db import migrate
from ocmer.db.runs import (
    ERROR_REASON_MAX_LENGTH,
    EVALUATION_RESULTS,
    InvalidRunTransition,
    RunNotFound,
    UnknownTestCase,
    create_run,
    describe_failure,
    finish_run,
    mark_run_started,
    record_cleanup,
    record_metrics,
    record_test_result,
)
from ocmer.db.run_queries import get_run_detail
from ocmer.db.scenarios import save_scenario
from ocmer.db.setup import prepare_database


@pytest.fixture
def plan_id(conn, example_data):
    """The example scenario, saved as a test plan."""
    return save_scenario(conn, Scenario.model_validate(example_data))


def test_run_record_exists_before_the_environment_starts(conn, plan_id):
    run = create_run(conn, plan_id)

    row = conn.execute(
        "SELECT plan_id, status, started_at, completed_at FROM ocmer.scenario_executions"
        " WHERE execution_id = %s",
        (run.execution_id,),
    ).fetchone()
    assert str(row[0]) == plan_id  # links to exactly one scenario
    assert row[1] == "pending"  # not started yet
    assert row[2] is None and row[3] is None


def test_every_run_gets_a_unique_run_id(conn, plan_id):
    keys = {create_run(conn, plan_id).run_key for _ in range(10)}
    assert len(keys) == 10
    assert all(key.startswith("run-") for key in keys)


def test_caller_can_choose_the_run_id(conn, plan_id):
    run = create_run(conn, plan_id, run_key="run-0001")
    assert run.run_key == "run-0001"
    with pytest.raises(psycopg.errors.UniqueViolation):
        with conn.transaction():
            create_run(conn, plan_id, run_key="run-0001")


def test_run_keeps_what_the_scenario_looked_like_when_it_started(conn, plan_id):
    create_run(conn, plan_id, run_key="run-0001")
    # Edit the plan after the run was created; the run's record doesn't change.
    conn.execute("UPDATE ocmer.test_plans SET title = 'Renamed' WHERE plan_id = %s", (plan_id,))
    row = conn.execute(
        "SELECT scenario_title_snapshot, template_key_snapshot, environment_settings_snapshot"
        " FROM ocmer.scenario_executions WHERE run_key = 'run-0001'"
    ).fetchone()
    assert row[0] != "Renamed"
    assert row[1] == "linux-basic"
    assert row[2] != {}


def test_run_status_moves_pending_to_running_to_passed(conn, plan_id):
    run = create_run(conn, plan_id, run_key="run-0001")

    mark_run_started(conn, run.run_key)
    row = conn.execute("SELECT status, started_at FROM ocmer.scenario_executions"
                       " WHERE run_key = 'run-0001'").fetchone()
    assert row[0] == "running"
    assert row[1] is not None

    finish_run(conn, run.run_key, "passed")
    row = conn.execute("SELECT status, completed_at FROM ocmer.scenario_executions"
                       " WHERE run_key = 'run-0001'").fetchone()
    assert row[0] == "passed"
    assert row[1] is not None


def test_a_killed_run_records_who_and_why(conn, plan_id):
    run = create_run(conn, plan_id, run_key="run-0001")
    mark_run_started(conn, run.run_key)

    finish_run(conn, run.run_key, "killed", killed_by="operator", kill_reason="taking too long")
    row = conn.execute("SELECT status, killed_by, killed_at, kill_reason"
                       " FROM ocmer.scenario_executions WHERE run_key = 'run-0001'").fetchone()
    assert row == ("killed", "operator", row[2], "taking too long")
    assert row[2] is not None


def test_a_finished_run_can_not_change_again(conn, plan_id):
    run = create_run(conn, plan_id, run_key="run-0001")
    finish_run(conn, run.run_key, "failed")  # failed while still pending, e.g. provisioning

    with pytest.raises(InvalidRunTransition):
        finish_run(conn, run.run_key, "passed")
    with pytest.raises(InvalidRunTransition):
        mark_run_started(conn, run.run_key)
    assert conn.execute("SELECT status FROM ocmer.scenario_executions"
                        " WHERE run_key = 'run-0001'").fetchone()[0] == "failed"


def test_an_unknown_run_id_does_nothing(conn):
    with pytest.raises(RunNotFound):
        create_run(conn, "00000000-0000-0000-0000-000000000000")
    with pytest.raises(InvalidRunTransition):
        mark_run_started(conn, "run-missing")
    with pytest.raises(InvalidRunTransition):
        finish_run(conn, "run-missing", "passed")


def test_only_real_end_statuses_are_allowed(conn, plan_id):
    run = create_run(conn, plan_id, run_key="run-0001")
    with pytest.raises(ValueError):
        finish_run(conn, run.run_key, "running")
    with pytest.raises(ValueError):
        finish_run(conn, run.run_key, "Queued")  # the spec's old statuses are not accepted


def result_rows(conn, execution_id):
    return conn.execute(
        "SELECT test_case_key, execution_order, action, expected_outcome, actual_outcome, result, duration_seconds"
        " FROM ocmer.execution_test_results WHERE execution_id = %s ORDER BY execution_order",
        (execution_id,),
    ).fetchall()


def test_a_new_run_has_a_pending_result_for_every_test_case(conn, plan_id, example_data):
    run = create_run(conn, plan_id)

    assert result_rows(conn, run.execution_id) == [
        (case["test_case_id"], order, case["action"], case["expected_outcome"], None, "pending", None)
        for order, case in enumerate(example_data["test_cases"], start=1)
    ]


def test_run_results_keep_the_test_cases_as_they_were_when_the_run_started(conn, plan_id, example_data):
    run = create_run(conn, plan_id)
    # Edit the plan's test cases after the run was created; the run's results don't change.
    conn.execute(
        "UPDATE ocmer.test_cases SET objective = 'Renamed', expected_outcome_detail = 'Changed'"
        " WHERE test_case_id IN (SELECT test_case_id FROM ocmer.test_plan_cases WHERE plan_id = %s)",
        (plan_id,),
    )

    rows = result_rows(conn, run.execution_id)
    assert [row[2] for row in rows] == [case["action"] for case in example_data["test_cases"]]
    assert [row[3] for row in rows] == [case["expected_outcome"] for case in example_data["test_cases"]]


def test_missing_expected_text_falls_back_to_the_outcome_code(conn, plan_id):
    conn.execute(
        "UPDATE ocmer.test_cases SET expected_outcome_detail = NULL"
        " WHERE test_case_id IN (SELECT test_case_id FROM ocmer.test_plan_cases WHERE plan_id = %s)",
        (plan_id,),
    )
    run = create_run(conn, plan_id)

    assert {row[3] for row in result_rows(conn, run.execution_id)} == {"Exploit_Success"}


def test_a_plan_without_test_cases_still_gets_a_run(conn, plan_id):
    empty_plan_id = conn.execute(
        "INSERT INTO ocmer.test_plans (scenario_key, config_id, title)"
        " SELECT 'scn-empty', config_id, 'No test cases' FROM ocmer.test_plans WHERE plan_id = %s"
        " RETURNING plan_id",
        (plan_id,),
    ).fetchone()[0]

    run = create_run(conn, str(empty_plan_id))
    assert run.status == "pending"
    assert result_rows(conn, run.execution_id) == []


def test_finishing_a_run_marks_the_test_cases_that_did_not_run(conn, plan_id):
    run = create_run(conn, plan_id, run_key="run-0001")
    mark_run_started(conn, run.run_key)
    conn.execute(
        "UPDATE ocmer.execution_test_results SET result = 'pass', actual_outcome = 'The setting is enabled.'"
        " WHERE execution_id = %s AND test_case_key = 'tc-01'",
        (run.execution_id,),
    )

    finish_run(conn, run.run_key, "killed", killed_by="operator", kill_reason="taking too long")

    # What ran before the kill is kept; the rest was skipped because the run ended first.
    assert {row[0]: row[5] for row in result_rows(conn, run.execution_id)} == {"tc-01": "pass", "tc-02": "not_run"}


def test_a_run_finished_before_it_started_has_no_pending_test_cases(conn, plan_id):
    run = create_run(conn, plan_id, run_key="run-0001")
    finish_run(conn, run.run_key, "error")  # e.g. the environment never came up

    assert {row[5] for row in result_rows(conn, run.execution_id)} == {"not_run"}


def test_a_running_run_records_how_each_test_case_turned_out(conn, plan_id):
    run = create_run(conn, plan_id, run_key="run-0001")
    mark_run_started(conn, run.run_key)

    record_test_result(
        conn, run.run_key, "tc-02", "fail", actual_outcome="Connection refused.", duration_seconds=30.5
    )

    assert [row[4:] for row in result_rows(conn, run.execution_id)] == [
        (None, "pending", None),
        ("Connection refused.", "fail", 30.5),
    ]


def test_recording_a_test_case_again_replaces_its_result(conn, plan_id):
    run = create_run(conn, plan_id, run_key="run-0001")
    mark_run_started(conn, run.run_key)
    record_test_result(conn, run.run_key, "tc-01", EVALUATION_RESULTS["INTERRUPTED"])

    record_test_result(conn, run.run_key, "tc-01", "pass", actual_outcome="The setting is enabled.")  # a retry

    assert result_rows(conn, run.execution_id)[0][4:6] == ("The setting is enabled.", "pass")


def test_test_case_results_can_only_change_while_the_run_is_running(conn, plan_id):
    create_run(conn, plan_id, run_key="run-0001")
    with pytest.raises(InvalidRunTransition):
        record_test_result(conn, "run-0001", "tc-01", "pass")  # not started yet

    mark_run_started(conn, "run-0001")
    finish_run(conn, "run-0001", "failed")
    with pytest.raises(InvalidRunTransition):
        record_test_result(conn, "run-0001", "tc-01", "pass")  # already finished


def test_a_result_needs_a_real_run_test_case_and_result(conn, plan_id):
    with pytest.raises(RunNotFound):
        record_test_result(conn, "run-unknown", "tc-01", "pass")

    create_run(conn, plan_id, run_key="run-0001")
    mark_run_started(conn, "run-0001")
    with pytest.raises(UnknownTestCase):
        record_test_result(conn, "run-0001", "tc-99", "pass")
    for result in ("pending", "PASS"):  # pending is only for test cases that haven't run yet
        with pytest.raises(ValueError):
            record_test_result(conn, "run-0001", "tc-01", result)


def peaks(conn, run_key):
    return conn.execute(
        "SELECT peak_cpu_percent, peak_memory_mb FROM ocmer.scenario_executions WHERE run_key = %s", (run_key,)
    ).fetchone()


def test_peak_measurements_only_go_up(conn, plan_id):
    create_run(conn, plan_id, run_key="run-0001")

    record_metrics(conn, "run-0001", peak_cpu_percent=150.0, peak_memory_mb=400.0)
    record_metrics(conn, "run-0001", peak_cpu_percent=90.0)  # lower, and memory wasn't measured
    record_metrics(conn, "run-0001", peak_memory_mb=512.0)

    assert peaks(conn, "run-0001") == (150, 512)


def test_measurements_must_be_zero_or_more_for_a_real_run(conn, plan_id):
    create_run(conn, plan_id, run_key="run-0001")
    for bad in (-1, float("nan")):
        with pytest.raises(ValueError):
            record_metrics(conn, "run-0001", peak_cpu_percent=bad)
        with pytest.raises(ValueError):
            record_metrics(conn, "run-0001", peak_memory_mb=bad)
    with pytest.raises(RunNotFound):
        record_metrics(conn, "run-unknown", peak_cpu_percent=10)

    assert peaks(conn, "run-0001") == (None, None)


def cleanup(conn, run_key):
    return conn.execute(
        "SELECT cleanup_status, cleanup_error FROM ocmer.scenario_executions WHERE run_key = %s", (run_key,)
    ).fetchone()


def test_a_cleanup_result_can_be_recorded_and_replaced(conn, plan_id):
    create_run(conn, plan_id, run_key="run-0001")

    record_cleanup(conn, "run-0001", "failed", "Network ocmer-run-0001-network was still present")
    assert cleanup(conn, "run-0001") == ("failed", "Network ocmer-run-0001-network was still present")

    record_cleanup(conn, "run-0001", "verified")  # a retried teardown worked
    assert cleanup(conn, "run-0001") == ("verified", None)


def test_only_real_cleanup_results_are_allowed(conn, plan_id):
    create_run(conn, plan_id, run_key="run-0001")
    with pytest.raises(ValueError):
        record_cleanup(conn, "run-0001", "ok")
    with pytest.raises(ValueError):
        record_cleanup(conn, "run-0001", "verified", "something was left behind")
    with pytest.raises(RunNotFound):
        record_cleanup(conn, "run-unknown", "verified")

    assert cleanup(conn, "run-0001") == (None, None)


@pytest.mark.parametrize("error", [None, "", "   "])
def test_a_failed_cleanup_must_say_what_went_wrong(conn, plan_id, error):
    create_run(conn, plan_id, run_key="run-0001")
    with pytest.raises(ValueError):
        record_cleanup(conn, "run-0001", "failed", error)

    assert cleanup(conn, "run-0001") == (None, None)


def test_a_malformed_cleanup_result_does_not_overwrite_a_valid_one(conn, plan_id):
    create_run(conn, plan_id, run_key="run-0001")
    record_cleanup(conn, "run-0001", "verified")

    with pytest.raises(ValueError):
        record_cleanup(conn, "run-0001", "ok")
    with pytest.raises(ValueError):
        record_cleanup(conn, "run-0001", "failed")

    assert cleanup(conn, "run-0001") == ("verified", None)


def test_a_missing_cleanup_result_is_not_reported_as_successful(conn, plan_id):
    create_run(conn, plan_id, run_key="run-0001")

    assert get_run_detail(conn, "run-0001").cleanup_status is None


def test_each_run_has_its_own_cleanup_result(conn, plan_id):
    create_run(conn, plan_id, run_key="run-0001")
    create_run(conn, plan_id, run_key="run-0002")

    record_cleanup(conn, "run-0001", "failed", "Container still exists")
    record_cleanup(conn, "run-0002", "verified")

    assert cleanup(conn, "run-0001") == ("failed", "Container still exists")
    assert cleanup(conn, "run-0002") == ("verified", None)


# ---- Why a run ended as error (5.14.1).

REASON = "The environment couldn't be started: startup of range 'run-0001' failed"


def test_an_error_run_can_say_why(conn, plan_id):
    create_run(conn, plan_id, run_key="run-0001")

    finish_run(conn, "run-0001", "error", error_reason=REASON)

    run = get_run_detail(conn, "run-0001")
    assert (run.status, run.error_reason) == ("error", REASON)


def test_an_error_run_without_a_reason_has_none(conn, plan_id):
    create_run(conn, plan_id, run_key="run-0001")

    finish_run(conn, "run-0001", "error")

    assert get_run_detail(conn, "run-0001").error_reason is None


@pytest.mark.parametrize(
    "ending",
    [
        {"status": "passed"},
        {"status": "failed"},
        {"status": "killed", "killed_by": "operator", "kill_reason": "Too slow"},
    ],
)
def test_only_an_error_run_has_a_reason(conn, plan_id, ending):
    create_run(conn, plan_id, run_key="run-0001")

    with pytest.raises(ValueError, match="Only an error run has an error reason"):
        finish_run(conn, "run-0001", **ending, error_reason=REASON)

    assert get_run_detail(conn, "run-0001").status == "pending"


@pytest.mark.parametrize("reason", ["", "   "])
def test_an_error_reason_cant_be_blank(conn, plan_id, reason):
    create_run(conn, plan_id, run_key="run-0001")

    with pytest.raises(ValueError, match="can't be blank"):
        finish_run(conn, "run-0001", "error", error_reason=reason)

    assert get_run_detail(conn, "run-0001").status == "pending"


def test_the_database_keeps_reasons_to_error_runs(conn, plan_id):
    # finish_run's rules again, for anything that writes the column directly (migration 0006).
    create_run(conn, plan_id, run_key="run-0001")
    set_reason = "UPDATE ocmer.scenario_executions SET error_reason = %s WHERE run_key = 'run-0001'"

    rejects(conn, set_reason, (REASON,))  # the run is pending
    finish_run(conn, "run-0001", "error")
    rejects(conn, set_reason, ("  ",))
    conn.execute(set_reason, (REASON,))
    # A run can't stop being an error run and keep its reason.
    rejects(conn, "UPDATE ocmer.scenario_executions SET status = 'failed' WHERE run_key = 'run-0001'")


def test_runs_saved_before_migration_0006_keep_their_status_and_have_no_reason(
    empty_database_url, example_data, tmp_path, monkeypatch
):
    # Set the database up as it was before 0006, with a run that ended as error and one still pending.
    migrations_dir = migrate.MIGRATIONS_DIR
    for version, path in migrate.find_migrations():
        if version < "0006":
            shutil.copy(path, tmp_path / path.name)
    monkeypatch.setattr(migrate, "MIGRATIONS_DIR", tmp_path)
    prepare_database(empty_database_url)
    with psycopg.connect(empty_database_url) as conn:
        plan_id = save_scenario(conn, Scenario.model_validate(example_data))
        create_run(conn, plan_id, run_key="run-0001")
        conn.execute(
            "UPDATE ocmer.scenario_executions SET status = 'error', completed_at = now() WHERE run_key = 'run-0001'"
        )
        create_run(conn, plan_id, run_key="run-0002")

    # 0006 and every migration after it, from the real folder, since the runs are read as the code
    # reads runs today.
    for path in sorted(migrations_dir.glob("*.sql")):
        if path.name[:4] >= "0006":
            shutil.copy(path, tmp_path / path.name)
    prepare_database(empty_database_url)

    with psycopg.connect(empty_database_url) as conn:
        runs = [get_run_detail(conn, run_key) for run_key in ("run-0001", "run-0002")]
        assert [(run.status, run.error_reason) for run in runs] == [("error", None), ("pending", None)]
        finish_run(conn, "run-0002", "error", error_reason=REASON)
        assert get_run_detail(conn, "run-0002").error_reason == REASON


def test_a_failure_is_described_on_one_line():
    error = RuntimeError(
        "creation of range 'run-0001' failed. Original failure:\n  command failed: docker compose up\nCannot connect"
    )

    assert describe_failure("The environment couldn't be created", error) == (
        "The environment couldn't be created: creation of range 'run-0001' failed. Original failure: "
        "command failed: docker compose up Cannot connect"
    )
    # An error with no message leaves only what couldn't be done.
    assert describe_failure("The run stopped", RuntimeError()) == "The run stopped"


def test_a_long_failure_keeps_its_start_and_its_end():
    # A lifecycle error starts with what happened to the environment and ends with Docker's own words.
    error = RuntimeError("creation failed. " + "x" * 5000 + " Cannot connect to the Docker daemon")

    reason = describe_failure("The environment couldn't be created", error)

    assert len(reason) == ERROR_REASON_MAX_LENGTH
    assert reason.startswith("The environment couldn't be created: creation failed. ")
    assert reason.endswith(" Cannot connect to the Docker daemon")
    assert " ... " in reason

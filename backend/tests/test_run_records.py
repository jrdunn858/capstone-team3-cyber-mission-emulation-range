"""Run records (2.4.4): created before the environment starts, unique ID, status updates.

Needs a running PostgreSQL (see README). Skipped if it can't connect.
"""

import psycopg
import pytest

from ocmer.api.schemas.scenarios import Scenario
from ocmer.db.runs import (
    InvalidRunTransition,
    RunNotFound,
    create_run,
    finish_run,
    mark_run_started,
)
from ocmer.db.scenarios import save_scenario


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

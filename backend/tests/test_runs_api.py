"""GET /api/runs (5.2.1): every run, newest first.

Needs a running PostgreSQL (see README). Skipped if it can't connect.
"""

from datetime import UTC, datetime

import psycopg
import pytest
from fastapi.testclient import TestClient

from ocmer.api.app import app
from ocmer.api.deps import get_conn
from ocmer.api.schemas.runs import RunSummary
from ocmer.api.schemas.scenarios import Scenario
from ocmer.config import settings
from ocmer.db.runs import create_run, finish_run
from ocmer.db.scenarios import save_scenario
from ocmer.db.setup import prepare_database


@pytest.fixture
def plan_id(conn, example_data):
    """The example scenario, saved as a test plan."""
    return save_scenario(conn, Scenario.model_validate(example_data))


def set_columns(conn, run_key, **columns):
    """Set columns of a run directly, so a test controls the times and status exactly."""
    assignments = ", ".join(f"{name} = %s" for name in columns)
    conn.execute(
        f"UPDATE ocmer.scenario_executions SET {assignments} WHERE run_key = %s", (*columns.values(), run_key)
    )


def at(hour, minute=0, second=0, microsecond=0):
    return datetime(2026, 10, 26, hour, minute, second, microsecond, tzinfo=UTC)


def runs_by_id(api_client):
    return {run["run_id"]: run for run in api_client.get("/api/runs").json()}


def test_no_runs_is_an_empty_list(api_client):
    response = api_client.get("/api/runs")
    assert response.status_code == 200
    assert response.json() == []


def test_runs_are_listed_newest_created_first(api_client, conn, plan_id):
    for key in ("run-0001", "run-0002", "run-0003"):
        create_run(conn, plan_id, run_key=key)
    # Created in the opposite order to their IDs, so the IDs can't be what orders them.
    set_columns(conn, "run-0001", created_at=at(12))
    set_columns(conn, "run-0002", created_at=at(10))
    set_columns(conn, "run-0003", created_at=at(11))

    assert [run["run_id"] for run in api_client.get("/api/runs").json()] == ["run-0001", "run-0003", "run-0002"]


def test_a_run_that_has_not_started_is_listed_before_older_started_runs(api_client, conn, plan_id):
    create_run(conn, plan_id, run_key="run-0001")
    create_run(conn, plan_id, run_key="run-0002")
    set_columns(conn, "run-0001", created_at=at(10), status="passed", started_at=at(10, 1), completed_at=at(10, 2))
    set_columns(conn, "run-0002", created_at=at(11))  # still pending, so it has no start time

    assert [run["run_id"] for run in api_client.get("/api/runs").json()] == ["run-0002", "run-0001"]


def test_runs_created_at_the_same_moment_are_ordered_by_run_id(api_client, conn, plan_id):
    # Created in one transaction, so they share created_at; the order is still the same every time.
    for key in ("run-0001", "run-0002", "run-0003"):
        create_run(conn, plan_id, run_key=key)

    assert [run["run_id"] for run in api_client.get("/api/runs").json()] == ["run-0003", "run-0002", "run-0001"]


def test_a_summary_has_the_contract_fields(api_client, conn, plan_id, example_data):
    create_run(conn, plan_id, run_key="run-0001")

    [run] = api_client.get("/api/runs").json()

    assert run == {
        "run_id": "run-0001",
        "scenario_id": example_data["scenario_id"],
        "scenario_name": example_data["scenario_name"],
        "target_template": example_data["target_template"],
        "status": "pending",
        "started_at": None,
        "ended_at": None,
        "duration_seconds": None,
    }
    RunSummary.model_validate(run)


def test_a_run_keeps_the_scenario_name_it_started_with(api_client, conn, plan_id, example_data):
    create_run(conn, plan_id, run_key="run-0001")
    conn.execute("UPDATE ocmer.test_plans SET title = 'Renamed' WHERE plan_id = %s", (plan_id,))

    [run] = api_client.get("/api/runs").json()

    assert run["scenario_name"] == example_data["scenario_name"]


def test_durations(api_client, conn, plan_id):
    for key in ("run-passed", "run-running", "run-pending", "run-killed-early"):
        create_run(conn, plan_id, run_key=key)
    set_columns(conn, "run-passed", status="passed", started_at=at(10), completed_at=at(10, 0, 12, 345000))
    # Started 90 seconds ago by the database's clock, the clock the API measures running runs with.
    conn.execute(
        "UPDATE ocmer.scenario_executions SET status = 'running',"
        " started_at = clock_timestamp() - interval '90 seconds' WHERE run_key = 'run-running'"
    )
    finish_run(conn, "run-killed-early", "killed", killed_by="operator", kill_reason="not needed")

    runs = runs_by_id(api_client)

    assert runs["run-passed"]["duration_seconds"] == pytest.approx(12.345)
    assert 90 <= runs["run-running"]["duration_seconds"] < 150  # measured to now
    # A run that never started has no duration, even if it ended.
    assert runs["run-pending"]["duration_seconds"] is None
    assert runs["run-killed-early"]["started_at"] is None
    assert runs["run-killed-early"]["ended_at"] is not None
    assert runs["run-killed-early"]["duration_seconds"] is None


def test_times_are_utc_whatever_the_database_time_zone(api_client, conn, plan_id):
    create_run(conn, plan_id, run_key="run-0001")
    set_columns(conn, "run-0001", status="passed", started_at=at(10), completed_at=at(10, 1))
    conn.execute("SET TIME ZONE 'America/New_York'")

    [run] = api_client.get("/api/runs").json()

    assert run["started_at"] == "2026-10-26T10:00:00Z"
    assert run["ended_at"] == "2026-10-26T10:01:00Z"


def test_an_unreachable_database_is_a_503_without_details(api_client):
    def unreachable():
        raise psycopg.OperationalError(
            'connection to server at "db.internal" failed: password authentication failed for user "secret_user"'
        )

    app.dependency_overrides[get_conn] = unreachable  # the api_client fixture removes it afterwards

    response = api_client.get("/api/runs")

    assert response.status_code == 503
    assert response.json() == {"detail": "The database is not reachable."}
    assert "db.internal" not in response.text and "secret_user" not in response.text


def test_the_api_reads_the_configured_database(empty_database_url, monkeypatch, example_data):
    """The other tests share their own connection with the API; this one uses the real get_conn."""
    prepare_database(empty_database_url)
    with psycopg.connect(empty_database_url) as conn:  # committed when the block ends
        create_run(conn, save_scenario(conn, Scenario.model_validate(example_data)), run_key="run-0001")
    monkeypatch.setattr(settings, "database_url", empty_database_url)

    response = TestClient(app).get("/api/runs")

    assert response.status_code == 200
    assert [run["run_id"] for run in response.json()] == ["run-0001"]

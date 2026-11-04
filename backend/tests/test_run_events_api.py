"""GET /api/runs/{run_id}/events (5.3.2): a run's attacker events, oldest first.

Needs a running PostgreSQL (see README). Skipped if it can't connect.
"""

import json

import psycopg
import pytest

from ocmer.api.app import app
from ocmer.api.deps import get_conn
from ocmer.api.schemas.runs import AttackerEvent
from ocmer.api.schemas.scenarios import Scenario
from ocmer.config import settings
from ocmer.db.runs import create_run
from ocmer.db.scenarios import save_scenario
from ocmer.services.attacker_event_log import AttackerEventLog
from ocmer.services.attacker_event_recorder import AttackerEventRecorder
from ocmer.services.event_log import event_log_path


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    """Event logs go in a temporary folder, not the repository's data folder."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    return tmp_path


@pytest.fixture
def run_id(conn, example_data):
    """A run of the example scenario."""
    plan_id = save_scenario(conn, Scenario.model_validate(example_data))
    return create_run(conn, plan_id, run_key="run-0001").run_key


def write_log(run_id, *events):
    path = event_log_path(run_id)
    path.parent.mkdir(parents=True)
    path.write_text("".join(f"{json.dumps(event)}\n" for event in events), encoding="utf-8")


def test_an_unknown_run_is_a_404_even_if_it_has_a_log(api_client):
    write_log("run-unknown", {"timestamp": "2026-10-28T14:02:10Z", "run_id": "run-unknown", "action": "event_a"})

    response = api_client.get("/api/runs/run-unknown/events")

    assert response.status_code == 404
    assert response.json() == {"detail": "Run run-unknown not found"}


def test_a_run_without_a_log_has_no_events(api_client, run_id):
    response = api_client.get(f"/api/runs/{run_id}/events")

    assert response.status_code == 200
    assert response.json() == []


def test_the_events_are_oldest_first_in_utc_and_match_the_contract(api_client, run_id):
    write_log(
        run_id,
        {
            "timestamp": "2026-10-28T10:02:40-04:00",
            "run_id": run_id,
            "test_case_id": None,
            "action": "event_b",
            "detail": None,
        },
        {
            "timestamp": "2026-10-28T14:02:12Z",
            "run_id": run_id,
            "test_case_id": "tc-01",
            "action": "event_a",
            "detail": "detail a",
        },
    )

    response = api_client.get(f"/api/runs/{run_id}/events")

    assert response.status_code == 200
    assert response.json() == [
        {
            "timestamp": "2026-10-28T14:02:12Z",
            "run_id": run_id,
            "test_case_id": "tc-01",
            "action": "event_a",
            "detail": "detail a",
        },
        {
            "timestamp": "2026-10-28T14:02:40Z",
            "run_id": run_id,
            "test_case_id": None,
            "action": "event_b",
            "detail": None,
        },
    ]
    for event in response.json():
        AttackerEvent.model_validate(event)


def test_an_unreachable_database_is_a_503(api_client):
    def unreachable():
        raise psycopg.OperationalError("connection failed")

    app.dependency_overrides[get_conn] = unreachable  # the api_client fixture removes it afterwards

    response = api_client.get("/api/runs/run-0001/events")

    assert response.status_code == 503
    assert response.json() == {"detail": "The database is not reachable."}


def test_events_from_the_attacker_event_recorder_are_returned(api_client, run_id):
    recorder = AttackerEventRecorder(run_id, event_log=AttackerEventLog(run_id))
    event = recorder.record_action(
        "file_read", source="attacker_execution", test_case_id="tc-01", detail="Read a file."
    )

    response = api_client.get(f"/api/runs/{run_id}/events")

    assert response.status_code == 200
    assert [AttackerEvent.model_validate(item) for item in response.json()] == [event]

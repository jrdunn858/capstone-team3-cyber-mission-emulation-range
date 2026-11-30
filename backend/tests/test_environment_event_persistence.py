"""Epic 4.7.3: JSONL persistence and API retrieval are scoped to real runs.

The unit/API tests use an in-memory fake for the PostgreSQL existence query;
no real PostgreSQL or Docker is needed. The final test exercises the actual
PostgreSQL-backed route when the project's DB test fixtures are available.
"""

from __future__ import annotations

import json
import subprocess

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from ocmer.api.app import app
from ocmer.api.deps import get_conn
from ocmer.api.schemas.scenarios import Scenario
from ocmer.config import settings
from ocmer.db.runs import RunNotFound, create_run
from ocmer.db.scenarios import save_scenario
from ocmer.services.environment_collection import RunEnvironmentCollector
from ocmer.services.environment_event_log import EnvironmentEventLog
from ocmer.services.environment_event_repository import (
    get_run_environment_events,
    persist_environment_event,
)

RUN_A = "run-473-a"
RUN_B = "run-473-b"
T0 = "2026-11-29T18:00:15Z"


class FakeQueryResult:
    def __init__(self, exists):
        self.exists = exists

    def fetchone(self):
        return (1,) if self.exists else None


class FakeConn:
    def __init__(self, *run_ids):
        self.registered = set(run_ids)
        self.lookups = []

    def execute(self, query, params):
        assert "ocmer.scenario_executions" in query
        assert "WHERE run_key = %s" in query
        (run_id,) = params
        self.lookups.append(run_id)
        return FakeQueryResult(run_id in self.registered)


@pytest.fixture(autouse=True)
def isolate_log_directory(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)


@pytest.fixture
def client():
    conn = FakeConn(RUN_A, RUN_B)
    app.dependency_overrides[get_conn] = lambda: conn
    try:
        yield TestClient(app), conn
    finally:
        app.dependency_overrides.pop(get_conn, None)


def identity(run_id=RUN_A):
    return {
        "event_type": "target_identity",
        "run_id": run_id,
        "timestamp": T0,
        "target_id": f"ocmer-{run_id}-linux-target-1",
        "source": "target_probe",
        "observed_os_id": "ubuntu",
        "observed_os_version_id": "24.04",
    }


def response(run_id=RUN_A):
    return {
        "event_type": "target_response",
        "run_id": run_id,
        "timestamp": T0,
        "target_id": f"ocmer-{run_id}-linux-target-1",
        "source": "target_probe",
        "probe": f"docker-exec://ocmer-{run_id}-linux-target-1/bin/true",
        "outcome": "responded",
        "response_time_ms": 174.89,
    }


def resource(run_id=RUN_A):
    target = f"ocmer-{run_id}-linux-target-1"
    return {
        "event_type": "resource_observation",
        "run_id": run_id,
        "timestamp": T0,
        "target_id": target,
        "source": "docker_inspect",
        "resource_kind": "container",
        "resource_id": target,
        "observed_state": "running",
    }


def recovery(run_id=RUN_A):
    return {
        "event_type": "recovery_check",
        "run_id": run_id,
        "timestamp": "2026-11-29T18:00:22Z",
        "source": "target_probe",
        "resource_id": "tcp://127.0.0.1:22",
        "recovered": True,
        "failure_observed_at": "2026-11-29T18:00:20Z",
        "recovered_at": "2026-11-29T18:00:22Z",
    }


def test_473_retrieve_multiple_environment_event_types_by_run_id(client):
    api, conn = client
    for event in (resource(), identity(), response(), recovery()):
        persist_environment_event(conn, event)

    reply = api.get(f"/api/runs/{RUN_A}/environment-events")
    assert reply.status_code == 200
    data = reply.json()
    assert [item["event_type"] for item in data] == [
        "resource_observation", "target_identity", "target_response", "recovery_check"
    ]
    assert all(item["run_id"] == RUN_A for item in data)
    assert data[1]["observed_os_version_id"] == "24.04"
    assert data[2]["response_time_ms"] == 174.89
    assert data[3]["recovery_time_ms"] == 2000.0
    assert all(item["timestamp"].endswith("Z") for item in data)


def test_473_two_runs_retrieve_only_their_own_events(client):
    api, conn = client
    persist_environment_event(conn, identity(RUN_A))
    persist_environment_event(conn, resource(RUN_A))
    persist_environment_event(conn, response(RUN_B))

    a = api.get(f"/api/runs/{RUN_A}/environment-events")
    b = api.get(f"/api/runs/{RUN_B}/environment-events")
    assert a.status_code == b.status_code == 200
    assert len(a.json()) == 2
    assert len(b.json()) == 1
    assert {item["run_id"] for item in a.json()} == {RUN_A}
    assert {item["run_id"] for item in b.json()} == {RUN_B}


def test_473_existing_run_without_events_returns_empty_list(client):
    api, _ = client
    reply = api.get(f"/api/runs/{RUN_A}/environment-events")
    assert reply.status_code == 200
    assert reply.json() == []


def test_473_unknown_run_is_404_even_if_orphan_file_exists(client):
    api, _ = client
    unknown = "run-473-unknown"
    EnvironmentEventLog(unknown).append(identity(unknown))

    reply = api.get(f"/api/runs/{unknown}/environment-events")
    assert reply.status_code == 404
    assert reply.json() == {"detail": f"Run {unknown} not found"}


def test_473_write_to_unregistered_run_rejected_without_creating_file():
    conn = FakeConn(RUN_A)
    with pytest.raises(RunNotFound, match="not found"):
        persist_environment_event(conn, response(RUN_B))
    assert not EnvironmentEventLog(RUN_B).path.exists()


def test_473_missing_run_id_rejected_and_no_file_written():
    conn = FakeConn(RUN_A)
    event = response()
    event.pop("run_id")
    with pytest.raises(ValidationError):
        persist_environment_event(conn, event)
    assert not EnvironmentEventLog(RUN_A).path.exists()
    assert conn.lookups == []


@pytest.mark.parametrize("bad_id", ["", "Not-A-Run", "run-../other", "run-../../etc/passwd"])
def test_473_invalid_run_id_cannot_be_persisted(bad_id):
    conn = FakeConn(RUN_A)
    with pytest.raises((ValidationError, ValueError)):
        persist_environment_event(conn, response(bad_id))
    assert conn.lookups == [] or bad_id not in conn.registered


def test_473_corrupted_line_with_another_run_id_is_not_exposed(client):
    api, conn = client
    log = EnvironmentEventLog(RUN_A)
    persist_environment_event(conn, resource(RUN_A))
    with log.path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(identity(RUN_B)) + "\n")  # malformed ownership in A's file
    persist_environment_event(conn, response(RUN_A))

    reply = api.get(f"/api/runs/{RUN_A}/environment-events")
    assert reply.status_code == 200
    assert [item["event_type"] for item in reply.json()] == ["resource_observation", "target_response"]
    assert all(item["run_id"] == RUN_A for item in reply.json())


def test_473_truncated_or_invalid_jsonl_never_returns_fake_events(client):
    api, conn = client
    persist_environment_event(conn, identity())
    log = EnvironmentEventLog(RUN_A)
    with log.path.open("ab") as stream:
        stream.write(b'{"event_type":"target_response",')  # no newline: incomplete

    reply = api.get(f"/api/runs/{RUN_A}/environment-events")
    assert reply.status_code == 200
    assert [item["event_type"] for item in reply.json()] == ["target_identity"]

    # A later append starts a new line after an unfinished write.
    persist_environment_event(conn, resource())
    reply = api.get(f"/api/runs/{RUN_A}/environment-events")
    assert [item["event_type"] for item in reply.json()] == ["target_identity", "resource_observation"]


def test_473_mismatched_event_refused_by_scoped_low_level_log():
    log = EnvironmentEventLog(RUN_A)
    with pytest.raises(ValueError, match="another run"):
        log.append(response(RUN_B))
    assert not log.path.exists()


def test_473_stored_environment_log_survives_new_service_instance(client):
    _, conn = client
    persist_environment_event(conn, identity())
    # Simulate a new request, after the writer is gone.
    records = get_run_environment_events(FakeConn(RUN_A), RUN_A)
    assert len(records) == 1
    assert records[0].observed_os_id == "ubuntu"


def test_473_472_collector_output_is_retrievable_via_api(client):
    api, _ = client
    target = f"ocmer-{RUN_A}-linux-target-1"

    class Lifecycle:
        def status(self, run_id):
            assert run_id == RUN_A
            return {"range_id": run_id, "containers": [{"name": target, "status": "running"}]}

    def fake_run(command, **kwargs):
        assert command[:5] == ["docker", "exec", target, "timeout", "2"]
        if "/etc/os-release" in command:
            return subprocess.CompletedProcess(command, 0, 'ID=ubuntu\nVERSION_ID="24.04"\n', "")
        return subprocess.CompletedProcess(command, 0, "", "")

    collector = RunEnvironmentCollector(RUN_A, Lifecycle(), runner=fake_run)
    collector.start()
    collector.stop()
    reply = api.get(f"/api/runs/{RUN_A}/environment-events")
    assert reply.status_code == 200
    assert len(reply.json()) == 5  # observed 4.7.2 baseline and final
    assert {item["event_type"] for item in reply.json()} == {
        "target_identity", "target_response", "resource_observation"
    }


def test_473_real_postgres_run_membership_if_available(api_client, conn, example_data):
    """Exercises a real registered run; skipped by fixture without PostgreSQL."""
    plan_id = save_scenario(conn, Scenario.model_validate(example_data))
    run_id = create_run(conn, plan_id, run_key="run-473-db").run_key
    persist_environment_event(conn, identity(run_id))

    valid = api_client.get(f"/api/runs/{run_id}/environment-events")
    assert valid.status_code == 200
    assert len(valid.json()) == 1
    missing = api_client.get("/api/runs/run-473-not-in-db/environment-events")
    assert missing.status_code == 404


def test_473_a_run_whose_id_has_no_run_prefix_is_read_like_its_attacker_events(
    api_client, conn, example_data, tmp_path, monkeypatch
):
    # The database accepts the ID (migration 0004's rule), so every run endpoint reads it.
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    plan_id = save_scenario(conn, Scenario.model_validate(example_data))
    run_id = create_run(conn, plan_id, run_key="demo-473").run_key
    for path in ("events", "environment-events", "attack-footprint"):
        reply = api_client.get(f"/api/runs/{run_id}/{path}")
        assert reply.status_code == 200, (path, reply.text)
    assert api_client.get(f"/api/runs/{run_id}/environment-events").json() == []


def test_473_a_model_changed_after_it_was_validated_is_checked_again():
    from ocmer.services.environment_events import validate_environment_event

    conn = FakeConn(RUN_A)
    event = validate_environment_event(response())
    # model_copy(update=...) skips validation: a probe that timed out can't have a response time.
    tampered = event.model_copy(update={"outcome": "timed_out"})
    with pytest.raises(ValidationError, match="without a response"):
        persist_environment_event(conn, tampered)
    assert not EnvironmentEventLog(RUN_A).path.exists()

"""Epic 4.8.4: exercise the complete attack-footprint pipeline with isolated evidence.

These are synthetic, deliberately labeled observations, not evidence that the
Testing Center executed real attacks. The tests read/write REAL JSONL files and
REAL stored snapshots in tmp_path; only PostgreSQL run lookups are substituted.
No production run's data is created, overwritten, or touched.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from ocmer.api.app import app
from ocmer.api.deps import get_conn
from ocmer.api.schemas.runs import RunDetail
from ocmer.config import settings
from ocmer.db.runs import RunNotFound
from ocmer.services import attack_footprint_repository as repository
from ocmer.services import environment_event_repository
from ocmer.services.attacker_event_log import AttackerEventLog
from ocmer.services.environment_event_log import EnvironmentEventLog

RUN = "run-484-primary"
OTHER = "run-484-other"
T0 = datetime(2026, 11, 29, 18, 0, tzinfo=timezone.utc)


def at(seconds: int) -> datetime:
    return T0 + timedelta(seconds=seconds)


def run_detail(run_id: str = RUN, *, results: tuple[str, ...] = ("pass", "fail"),
               status: str = "failed", cleanup: str | None = "verified") -> RunDetail:
    return RunDetail.model_validate({
        "run_id": run_id,
        "scenario_id": "scn-484", "scenario_name": "4.8.4 isolated verification",
        "target_template": "linux-basic", "status": status,
        "started_at": T0,
        "ended_at": at(90) if status not in ("pending", "running") else None,
        "duration_seconds": 90 if status not in ("pending", "running") else None,
        "environment_config": {}, "peak_cpu_percent": None, "peak_memory_mb": None,
        "cleanup_status": cleanup, "cleanup_error": None, "killed_by": None,
        "killed_at": None, "kill_reason": None, "error_reason": None,
        "test_cases": [
            {"test_case_id": f"tc-{index:02d}", "action": "Representative test",
             "expected_outcome": "Observed", "actual_outcome": None,
             "result": result, "duration_seconds": 2}
            for index, result in enumerate(results, 1)
        ],
    })


def attacker(*, run: str = RUN, case: str = "tc-01", second: int = 0,
             action: str = "network_connection") -> dict:
    return {
        "source": "attacker_execution", "run_id": run, "timestamp": at(second),
        "test_case_id": case, "action": action, "detail": "Representative action",
    }


def response(*, run: str = RUN, case: str | None = "tc-01", second: int = 2,
             outcome: str = "connection_refused") -> dict:
    event = {
        "event_type": "target_response", "source": "target_probe", "run_id": run,
        "timestamp": at(second), "test_case_id": case,
        "target_id": f"ocmer-{run}-linux-target-1", "probe": "tcp://target:22",
        "outcome": outcome,
    }
    if outcome == "responded":
        event["response_time_ms"] = 12.5
    return event


def resource(*, run: str = RUN, case: str = "tc-01", second: int = 3,
             observed: str = "exited", baseline: str | None = "running") -> dict:
    event = {
        "event_type": "resource_observation", "source": "docker_inspect",
        "run_id": run, "timestamp": at(second), "test_case_id": case,
        "target_id": f"ocmer-{run}-linux-target-1", "resource_kind": "container",
        "resource_id": f"ocmer-{run}-linux-target-1", "observed_state": observed,
    }
    if baseline is not None:
        event.update(baseline_state=baseline, baseline_observed_at=at(0))
    return event


def recovery(*, run: str = RUN, case: str = "tc-02", second: int = 23,
             recovered: bool | None = True) -> dict:
    event = {
        "event_type": "recovery_check", "source": "target_probe", "run_id": run,
        "timestamp": at(second), "test_case_id": case,
        "resource_id": "tcp://target:22", "recovered": recovered,
    }
    if recovered is True:
        event.update(failure_observed_at=at(21), recovered_at=at(22))
    return event


def identity(run: str = RUN) -> dict:
    return {
        "event_type": "target_identity", "source": "target_probe", "run_id": run,
        "timestamp": at(1), "target_id": f"ocmer-{run}-linux-target-1",
        "observed_os_id": "ubuntu", "observed_os_version_id": "24.04",
    }


@pytest.fixture
def isolated_runs(tmp_path, monkeypatch):
    """Only DB membership is mocked; event readers, correlation, disk, and API are real."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    catalog = {RUN: run_detail(), OTHER: run_detail(OTHER, results=("pass",), status="passed")}
    monkeypatch.setattr(repository, "get_run_detail", lambda conn, run: catalog.get(run))
    monkeypatch.setattr(environment_event_repository, "run_exists", lambda conn, run: run in catalog)
    return catalog, tmp_path


def append_attacker(event: dict) -> None:
    AttackerEventLog(event["run_id"]).append(event)


def append_environment(event: dict) -> None:
    EnvironmentEventLog(event["run_id"]).append(event)


def write_representative_logs() -> None:
    # Two distinct test cases and multiple environment event types.
    append_attacker(attacker())
    append_attacker(attacker(case="tc-02", second=20, action="file_read"))
    append_environment(response())
    append_environment(resource())
    append_environment(response(case="tc-02", second=22, outcome="responded"))
    append_environment(recovery())
    # Context, not a correlate: OS identity and an unchanged resource.
    append_environment(identity())
    append_environment(resource(second=4, observed="running"))
    # Temporal outlier (more than 60 seconds after either attacker action).
    append_environment(response(second=200))


def generate() -> repository.StoredAttackFootprint:
    return repository.generate_and_store_attack_footprint(object(), RUN)


def stored() -> repository.StoredAttackFootprint:
    return repository.get_stored_attack_footprint(object(), RUN)


def get_file(folder, run=RUN):
    return folder / "runs" / run / "attack_footprint.json"


def test_representative_logs_generate_complete_persisted_run_footprint(isolated_runs):
    _, folder = isolated_runs
    write_representative_logs()
    result = generate()
    assert result.run_id == RUN
    assert result.run_status == "failed"  # a failed test can have complete evidence
    assert result.telemetry_status == "complete"
    assert result.missing_evidence == []
    assert result.footprint.attacker_event_count == 2
    assert result.footprint.environment_event_count == 7
    assert len(result.footprint.correlations) == 4
    assert get_file(folder).is_file()
    assert stored() == result  # REAL JSON snapshot round-trip


def test_events_retain_correct_run_test_case_sources_and_timestamps(isolated_runs):
    write_representative_logs()
    result = generate()
    assert {case.test_case_id for case in result.test_cases} == {"tc-01", "tc-02"}
    assert all(case.evidence_status == "complete" for case in result.test_cases)
    assert {case.test_result.value for case in result.test_cases} == {"pass", "fail"}
    assert len(result.test_cases[0].correlations) == 2
    assert len(result.test_cases[1].correlations) == 2
    for case in result.test_cases:
        for pair in case.correlations:
            assert pair.run_id == pair.attacker_event.run_id == pair.environment_event.run_id == RUN
            assert pair.attacker_event.test_case_id == pair.environment_event.test_case_id == case.test_case_id
            assert pair.attacker_event.source == "attacker_execution"
            assert pair.environment_event.source in {"target_probe", "docker_inspect"}
            assert pair.attacker_event.timestamp <= pair.environment_event.timestamp
            assert pair.time_delta_ms == pytest.approx(
                (pair.environment_event.timestamp - pair.attacker_event.timestamp).total_seconds() * 1000
            )
    assert stored().test_cases == result.test_cases


def test_observed_resource_change_and_recovery_keep_original_evidence(isolated_runs):
    write_representative_logs()
    result = generate()
    assert len(result.footprint.affected_resources) == 1
    affected = result.footprint.affected_resources[0]
    assert affected.resource_id == f"ocmer-{RUN}-linux-target-1"
    assert affected.baseline_state == "running"
    assert affected.observed_state == "exited"
    assert affected.source == "docker_inspect"
    assert affected.attribution == "unconfirmed"
    recovered = [pair.environment_event for pair in result.footprint.correlations
                 if pair.environment_event.event_type == "recovery_check"]
    assert len(recovered) == 1
    assert recovered[0].recovery_time_ms == 1000.0
    assert recovered[0].source == "target_probe"
    assert result.footprint.attribution == "unconfirmed"


def test_context_only_and_unrelated_events_are_not_correlated(isolated_runs):
    write_representative_logs()
    result = generate()
    environment_types = [str(pair.environment_event.event_type) for pair in result.footprint.correlations]
    assert "target_identity" not in environment_types
    assert all(pair.environment_event.timestamp != at(200) for pair in result.footprint.correlations)
    assert all(not (pair.environment_event.event_type == "resource_observation" and
                    pair.environment_event.observed_state == "running")
               for pair in result.footprint.correlations)
    assert result.footprint.unmatched_environment_count == 3


def test_foreign_run_records_in_foreign_files_cannot_leak(isolated_runs):
    _, folder = isolated_runs
    write_representative_logs()
    append_attacker(attacker(run=OTHER, case="tc-01", second=0))
    append_environment(response(run=OTHER, case="tc-01", second=2))
    result = generate()
    assert result.footprint.attacker_event_count == 2
    assert result.footprint.environment_event_count == 7
    assert all(pair.run_id == RUN for pair in result.footprint.correlations)
    assert not get_file(folder, OTHER).exists()


def test_foreign_run_records_injected_into_own_log_are_skipped(isolated_runs):
    _, folder = isolated_runs
    write_representative_logs()
    attacker_path = folder / "runs" / RUN / "events.jsonl"
    environment_path = folder / "runs" / RUN / "environment_events.jsonl"
    with attacker_path.open("a", encoding="utf-8") as file:
        file.write(json.dumps({**attacker(run=OTHER), "timestamp": at(0).isoformat()}) + "\n")
    with environment_path.open("a", encoding="utf-8") as file:
        file.write(json.dumps({**response(run=OTHER), "timestamp": at(2).isoformat()}) + "\n")
    result = generate()
    assert result.telemetry_status == "complete"
    assert result.footprint.attacker_event_count == 2
    assert result.footprint.environment_event_count == 7
    assert len(result.footprint.correlations) == 4
    assert all(link.run_id == RUN for link in stored().footprint.correlations)


def test_missing_attacker_log_never_claims_complete_evidence(isolated_runs):
    append_environment(response())
    result = generate()
    assert result.telemetry_status == "incomplete"
    assert "no_attacker_events" in result.missing_evidence
    assert "no_correlated_events" in result.missing_evidence
    assert result.footprint.correlations == []
    assert result.test_cases[0].evidence_status == "incomplete"
    assert stored().telemetry_status == "incomplete"


def test_missing_environment_log_never_claims_complete_evidence(isolated_runs):
    append_attacker(attacker())
    result = generate()
    assert result.telemetry_status == "incomplete"
    assert "no_environment_events" in result.missing_evidence
    assert result.footprint.correlations == []


def test_missing_one_test_case_evidence_keeps_whole_footprint_incomplete(isolated_runs):
    append_attacker(attacker())
    append_environment(response())
    result = generate()
    assert result.test_cases[0].evidence_status == "complete"
    assert result.test_cases[1].evidence_status == "incomplete"
    assert "test_case_incomplete:tc-02" in result.missing_evidence
    assert result.telemetry_status == "incomplete"
    assert len(result.footprint.correlations) == 1


def test_not_run_case_cannot_be_complete_even_when_evidence_is_present(isolated_runs):
    catalog, _ = isolated_runs
    catalog[RUN] = run_detail(results=("pass", "not_run"))
    write_representative_logs()
    result = generate()
    assert result.telemetry_status == "incomplete"
    assert result.test_cases[1].evidence_status == "incomplete"
    assert "test_case_not_executed_or_incomplete" in result.test_cases[1].missing_evidence


def test_unknown_test_case_evidence_cannot_be_claimed_by_valid_case(isolated_runs):
    write_representative_logs()
    append_attacker(attacker(case="tc-unknown", second=40))
    append_environment(response(case="tc-unknown", second=42))
    result = generate()
    assert result.telemetry_status == "incomplete"
    assert "unrecognized_test_case_evidence" in result.missing_evidence
    assert all(pair.attacker_event.test_case_id != "tc-unknown" for pair in result.footprint.correlations)
    assert all(pair.environment_event.test_case_id != "tc-unknown" for pair in result.footprint.correlations)


def test_unscoped_environment_evidence_cannot_be_assigned_to_specific_case(isolated_runs):
    append_attacker(attacker())
    append_environment(response(case=None))
    result = generate()
    assert len(result.footprint.correlations) == 1
    assert result.test_cases[0].correlations == []
    assert result.telemetry_status == "incomplete"


def test_unsupported_attacker_action_cannot_create_correlations(isolated_runs):
    _, folder = isolated_runs
    append_environment(response())
    # This bypasses event-log validation on purpose: simulates malformed input.
    attack_path = folder / "runs" / RUN / "events.jsonl"
    attack_path.parent.mkdir(parents=True, exist_ok=True)
    attack_path.write_text(json.dumps({**attacker(action="invented_attack"),
                                       "timestamp": at(0).isoformat()}) + "\n", encoding="utf-8")
    result = generate()
    assert result.footprint.attacker_event_count == 0
    assert result.footprint.correlations == []
    assert result.telemetry_status == "incomplete"


def test_missing_resource_baseline_is_not_claimed_affected(isolated_runs):
    append_attacker(attacker())
    append_environment(resource(baseline=None))
    result = generate()
    assert result.footprint.correlations == []
    assert result.footprint.affected_resources == []
    assert result.telemetry_status == "incomplete"


def test_missing_response_measurement_is_not_fabricated(isolated_runs):
    _, folder = isolated_runs
    append_attacker(attacker())
    env_path = folder / "runs" / RUN / "environment_events.jsonl"
    env_path.parent.mkdir(parents=True, exist_ok=True)
    # A 'responded' probe MUST include measured response_time_ms, so it should
    # be discarded by the reader, not counted as a valid event.
    env_path.write_text(json.dumps({**response(outcome="responded"),
                                    "timestamp": at(2).isoformat(),
                                    "response_time_ms": None}) + "\n", encoding="utf-8")
    result = generate()
    assert result.telemetry_status == "incomplete"
    assert result.footprint.environment_event_count == 0
    assert result.footprint.correlations == []


def test_no_run_record_rejects_generation_even_when_files_exist(isolated_runs):
    catalog, folder = isolated_runs
    write_representative_logs()
    del catalog[RUN]
    with pytest.raises(RunNotFound):
        generate()
    assert not get_file(folder).exists()


@pytest.mark.parametrize("status", ["pending", "running"])
def test_active_run_cannot_generate_final_artifact(isolated_runs, status):
    catalog, folder = isolated_runs
    catalog[RUN] = run_detail(status=status)
    write_representative_logs()
    with pytest.raises(repository.RunNotFinished):
        generate()
    assert not get_file(folder).exists()


def test_tampered_complete_label_with_missing_evidence_is_rejected_on_read(isolated_runs):
    _, folder = isolated_runs
    append_environment(response())
    generate()
    path = get_file(folder)
    blob = json.loads(path.read_text(encoding="utf-8"))
    blob["telemetry_status"] = "complete"
    path.write_text(json.dumps(blob), encoding="utf-8")
    with pytest.raises(repository.InvalidStoredFootprint):
        stored()


def test_tampered_saved_run_id_is_rejected_on_read(isolated_runs):
    _, folder = isolated_runs
    write_representative_logs()
    generate()
    path = get_file(folder)
    blob = json.loads(path.read_text(encoding="utf-8"))
    blob["run_id"] = OTHER
    path.write_text(json.dumps(blob), encoding="utf-8")
    with pytest.raises(repository.InvalidStoredFootprint):
        stored()


@pytest.fixture
def api(isolated_runs):
    app.dependency_overrides[get_conn] = lambda: object()
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.pop(get_conn, None)


def test_api_generates_and_returns_the_same_persisted_footprint(api, isolated_runs):
    write_representative_logs()
    generated = api.post(f"/api/runs/{RUN}/attack-footprint/generate")
    assert generated.status_code == 200, generated.text
    assert generated.json()["telemetry_status"] == "complete"
    loaded = api.get(f"/api/runs/{RUN}/attack-footprint/stored")
    assert loaded.status_code == 200, loaded.text
    assert loaded.json()["run_id"] == RUN
    assert loaded.json()["footprint"]["correlations"] == generated.json()["footprint"]["correlations"]
    assert {case["test_case_id"] for case in loaded.json()["test_cases"]} == {"tc-01", "tc-02"}


def test_api_rejects_missing_run_without_creating_a_snapshot(api, isolated_runs):
    _, folder = isolated_runs
    reply = api.post("/api/runs/run-484-does-not-exist/attack-footprint/generate")
    assert reply.status_code == 404
    assert not get_file(folder, "run-484-does-not-exist").exists()


def test_api_never_reports_environment_only_run_complete(api):
    append_environment(response())
    reply = api.post(f"/api/runs/{RUN}/attack-footprint/generate")
    assert reply.status_code == 200
    assert reply.json()["telemetry_status"] == "incomplete"
    assert reply.json()["footprint"]["correlations"] == []


def test_repeated_generation_is_idempotent_in_artifact_count(isolated_runs):
    _, folder = isolated_runs
    write_representative_logs()
    first = generate()
    second = generate()
    assert first.footprint == second.footprint
    assert len(list((folder / "runs" / RUN).glob("attack_footprint.json"))) == 1
    assert not list((folder / "runs" / RUN).glob(".attack_footprint-*.tmp"))

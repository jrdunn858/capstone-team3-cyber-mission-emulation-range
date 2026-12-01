"""Epic 4.8.3: durable, run-owned attack footprints and explicit incompleteness."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from ocmer.api.app import app
from ocmer.api.deps import get_conn
from ocmer.api.schemas.runs import RunDetail
from ocmer.db.runs import RunNotFound
from ocmer.services.attack_footprint_correlation import correlate_attack_footprint
from ocmer.services import attack_footprint_repository as repository

RUN = "run-483-001"
OTHER = "run-483-002"
T0 = datetime(2026, 11, 29, 18, 0, tzinfo=timezone.utc)
T1 = T0 + timedelta(seconds=3)


def run_detail(run_id=RUN, *, status="passed", results=("pass",), cleanup="verified"):
    return RunDetail.model_validate({
        "run_id": run_id, "scenario_id": "scn-483", "scenario_name": "Test 483",
        "target_template": "linux-basic", "status": status, "started_at": T0,
        "ended_at": T1 if status not in ("running", "pending") else None,
        "duration_seconds": 3 if status not in ("running", "pending") else None,
        "environment_config": {}, "peak_cpu_percent": None, "peak_memory_mb": None,
        "cleanup_status": cleanup, "cleanup_error": None, "killed_by": None,
        "killed_at": None, "kill_reason": None, "error_reason": None,
        "test_cases": [{
            "test_case_id": f"tc-{index:02d}", "action": "Run a test",
            "expected_outcome": "Observed", "actual_outcome": None,
            "result": result, "duration_seconds": 2,
        } for index, result in enumerate(results, 1)],
    })


def attack(run_id=RUN, *, case="tc-01", timestamp=T0):
    return {
        "source": "attacker_execution", "run_id": run_id, "timestamp": timestamp,
        "test_case_id": case, "action": "network_connection", "detail": "Checked port 22",
    }


def response(run_id=RUN, *, case="tc-01", timestamp=T1, outcome="responded"):
    event = {
        "event_type": "target_response", "source": "target_probe", "run_id": run_id,
        "timestamp": timestamp, "test_case_id": case,
        "target_id": f"ocmer-{run_id}-linux-target-1", "probe": "tcp://127.0.0.1:22",
        "outcome": outcome,
    }
    if outcome == "responded":
        event["response_time_ms"] = 12.5
    return event


def analyzed(run_id=RUN, *, attacks=None, environments=None):
    if attacks is None:
        attacks = [attack(run_id)]
    if environments is None:
        environments = [response(run_id)]
    return correlate_attack_footprint(run_id, attacker_events=attacks, environment_events=environments)


@pytest.fixture
def scenario(monkeypatch, tmp_path):
    state = {"run": run_detail(), "analysis": analyzed()}
    monkeypatch.setattr(repository, "get_run_detail", lambda conn, run: state["run"] if state["run"] and state["run"].run_id == run else None)
    monkeypatch.setattr(repository, "get_run_attack_footprint", lambda conn, run: state["analysis"])
    return state, tmp_path


def generate(state, folder):
    return repository.generate_and_store_attack_footprint(object(), RUN, data_dir=folder)


def test_complete_run_stores_retrievable_run_and_test_case_footprint(scenario):
    state, folder = scenario
    stored = generate(state, folder)
    assert stored.run_id == RUN
    assert stored.run_status == "passed"
    assert stored.telemetry_status == "complete"
    assert stored.missing_evidence == []
    assert len(stored.test_cases) == 1
    tc = stored.test_cases[0]
    assert (tc.run_id, tc.test_case_id, tc.test_result, tc.evidence_status) == (RUN, "tc-01", "pass", "complete")
    assert tc.correlations[0].attacker_event.source == "attacker_execution"
    assert tc.correlations[0].environment_event.source == "target_probe"
    assert tc.correlations[0].attacker_event.timestamp == T0
    assert tc.correlations[0].environment_event.timestamp == T1
    assert repository.get_stored_attack_footprint(object(), RUN, data_dir=folder) == stored
    assert (folder / "runs" / RUN / repository.FOOTPRINT_FILE_NAME).is_file()


def test_multiple_test_cases_are_associated_with_own_evidence(scenario):
    state, folder = scenario
    state["run"] = run_detail(results=("pass", "fail"), status="failed")
    later = T0 + timedelta(seconds=20)
    state["analysis"] = analyzed(
        attacks=[attack(), attack(case="tc-02", timestamp=later)],
        environments=[response(), response(case="tc-02", timestamp=later + timedelta(seconds=3))],
    )
    stored = generate(state, folder)
    assert stored.telemetry_status == "complete"  # A failed TEST can still have complete telemetry
    assert [tc.test_case_id for tc in stored.test_cases] == ["tc-01", "tc-02"]
    for tc in stored.test_cases:
        assert len(tc.correlations) == 1
        assert tc.correlations[0].attacker_event.test_case_id == tc.test_case_id
        assert tc.correlations[0].environment_event.test_case_id == tc.test_case_id
        assert tc.correlations[0].run_id == RUN


def test_empty_attacker_log_is_stored_only_as_incomplete(scenario):
    state, folder = scenario
    state["analysis"] = analyzed(attacks=[], environments=[response()])
    stored = generate(state, folder)
    assert stored.telemetry_status == "incomplete"
    assert "no_attacker_events" in stored.missing_evidence
    assert stored.footprint.correlations == []
    assert stored.test_cases[0].evidence_status == "incomplete"
    assert repository.get_stored_attack_footprint(object(), RUN, data_dir=folder).telemetry_status == "incomplete"


def test_missing_environment_data_does_not_invent_a_correlation(scenario):
    state, folder = scenario
    state["analysis"] = analyzed(environments=[])
    stored = generate(state, folder)
    assert stored.telemetry_status == "incomplete"
    assert "no_environment_events" in stored.missing_evidence
    assert "no_correlated_events" in stored.missing_evidence
    assert not stored.test_cases[0].correlations


def test_unexecuted_test_is_never_a_complete_footprint(scenario):
    state, folder = scenario
    state["run"] = run_detail(status="failed", results=("not_run",))
    stored = generate(state, folder)
    assert stored.telemetry_status == "incomplete"
    assert stored.test_cases[0].evidence_status == "incomplete"
    assert "test_case_not_executed_or_incomplete" in stored.test_cases[0].missing_evidence


@pytest.mark.parametrize("status", ["killed", "error"])
def test_terminal_abnormal_run_can_store_only_incomplete_snapshot(scenario, status):
    state, folder = scenario
    state["run"] = run_detail(status=status)
    stored = generate(state, folder)
    assert stored.telemetry_status == "incomplete"
    assert "run_did_not_complete_normally" in stored.missing_evidence


@pytest.mark.parametrize("status", ["pending", "running"])
def test_active_run_cannot_generate_a_final_snapshot(scenario, status):
    state, folder = scenario
    state["run"] = run_detail(status=status)
    with pytest.raises(repository.RunNotFinished):
        generate(state, folder)
    assert not (folder / "runs" / RUN / repository.FOOTPRINT_FILE_NAME).exists()


def test_unknown_run_rejected_even_if_orphan_file_exists(scenario):
    state, folder = scenario
    state["run"] = None
    orphan = folder / "runs" / RUN / repository.FOOTPRINT_FILE_NAME
    orphan.parent.mkdir(parents=True)
    orphan.write_text("{}", encoding="utf-8")
    with pytest.raises(RunNotFound):
        generate(state, folder)
    with pytest.raises(RunNotFound):
        repository.get_stored_attack_footprint(object(), RUN, data_dir=folder)
    assert orphan.read_text(encoding="utf-8") == "{}"


def test_cross_run_source_footprint_cannot_be_stored(scenario):
    state, folder = scenario
    state["analysis"] = analyzed(OTHER)
    with pytest.raises(ValidationError, match="different run"):
        generate(state, folder)
    assert not (folder / "runs" / RUN / repository.FOOTPRINT_FILE_NAME).exists()


def test_other_test_case_id_not_assigned_to_real_test_case(scenario):
    state, folder = scenario
    state["analysis"] = analyzed(attacks=[attack(case="tc-foreign")], environments=[response(case="tc-foreign")])
    stored = generate(state, folder)
    assert stored.telemetry_status == "incomplete"
    assert "unrecognized_test_case_evidence" in stored.missing_evidence
    assert stored.test_cases[0].correlations == []
    assert stored.footprint.correlations == []  # Unknown case not persisted as a correlation


def test_temporal_only_match_not_falsely_assigned_to_test_case(scenario):
    state, folder = scenario
    # A probe with no test case only counts when it got no answer (an answer is routine liveness).
    state["analysis"] = analyzed(environments=[response(case=None, outcome="connection_refused")])
    stored = generate(state, folder)
    assert len(stored.footprint.correlations) == 1
    assert stored.telemetry_status == "incomplete"
    assert stored.test_cases[0].correlations == []


def test_repeated_generation_replaces_artifact_without_corrupting_source(scenario):
    state, folder = scenario
    generate(state, folder)
    first_file = folder / "runs" / RUN / repository.FOOTPRINT_FILE_NAME
    state["analysis"] = analyzed(attacks=[])
    updated = generate(state, folder)
    assert updated.telemetry_status == "incomplete"
    assert len(list(first_file.parent.glob("*.json"))) == 1
    assert not list(first_file.parent.glob("*.tmp"))
    assert json.loads(first_file.read_text(encoding="utf-8"))["telemetry_status"] == "incomplete"


def test_tampered_claim_of_completeness_is_rejected_on_read(scenario):
    state, folder = scenario
    generate(state, folder)
    target = folder / "runs" / RUN / repository.FOOTPRINT_FILE_NAME
    payload = json.loads(target.read_text(encoding="utf-8"))
    payload["telemetry_status"] = "complete"
    payload["missing_evidence"] = ["no_attacker_events"]
    target.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(repository.InvalidStoredFootprint):
        repository.get_stored_attack_footprint(object(), RUN, data_dir=folder)


def test_tampered_cross_run_id_is_rejected_on_read(scenario):
    state, folder = scenario
    generate(state, folder)
    target = folder / "runs" / RUN / repository.FOOTPRINT_FILE_NAME
    payload = json.loads(target.read_text(encoding="utf-8"))
    payload["run_id"] = OTHER
    target.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(repository.InvalidStoredFootprint):
        repository.get_stored_attack_footprint(object(), RUN, data_dir=folder)


def test_missing_stored_footprint_is_distinguished_from_nonexistent_run(scenario):
    state, folder = scenario
    with pytest.raises(repository.StoredFootprintNotFound):
        repository.get_stored_attack_footprint(object(), RUN, data_dir=folder)


@pytest.mark.parametrize("bad_id", ["run-../other", "run-../../etc", "other-123", "run-"])
def test_invalid_or_unsafe_run_key_rejected_before_any_write(scenario, bad_id):
    state, folder = scenario
    with pytest.raises((ValueError, RunNotFound)):
        repository.generate_and_store_attack_footprint(object(), bad_id, data_dir=folder)


def test_complete_model_cannot_be_forged_from_missing_evidence(scenario):
    state, folder = scenario
    snapshot = generate(state, folder).model_dump(exclude_computed_fields=True)
    snapshot["missing_evidence"] = ["missing_telemetry"]
    with pytest.raises(ValidationError, match="Incomplete telemetry"):
        repository.StoredAttackFootprint.model_validate(snapshot)


@pytest.fixture
def api(scenario):
    state, folder = scenario
    import ocmer.services.attack_footprint_repository as repo
    # API calls use configured data_dir; tests keep this isolated from user files.
    from ocmer.config import settings
    original = settings.data_dir
    settings.data_dir = folder
    app.dependency_overrides[get_conn] = lambda: object()
    try:
        yield TestClient(app), state, folder
    finally:
        app.dependency_overrides.pop(get_conn, None)
        settings.data_dir = original


def test_api_generate_and_retrieve_persisted_snapshot(api):
    client, _, _ = api
    created = client.post(f"/api/runs/{RUN}/attack-footprint/generate")
    assert created.status_code == 200, created.text
    assert created.json()["telemetry_status"] == "complete"
    recovered = client.get(f"/api/runs/{RUN}/attack-footprint/stored")
    assert recovered.status_code == 200, recovered.text
    assert recovered.json()["run_id"] == RUN
    assert recovered.json()["test_cases"][0]["test_case_id"] == "tc-01"


def test_api_nonexistent_run_returns_404_on_generate_and_read(api):
    client, _, _ = api
    assert client.post(f"/api/runs/{OTHER}/attack-footprint/generate").status_code == 404
    assert client.get(f"/api/runs/{OTHER}/attack-footprint/stored").status_code == 404


def test_api_active_run_returns_409_on_generate(api):
    client, state, _ = api
    state["run"] = run_detail(status="running")
    response = client.post(f"/api/runs/{RUN}/attack-footprint/generate")
    assert response.status_code == 409


def test_api_existing_run_without_file_returns_404(api):
    client, _, _ = api
    assert client.get(f"/api/runs/{RUN}/attack-footprint/stored").status_code == 404


def test_pipeline_persists_snapshot_after_cleanup(monkeypatch):
    """Integration seam: finalize after stop/teardown, without relying on PostgreSQL."""
    from types import SimpleNamespace
    from ocmer.services import run_pipeline as pipeline

    calls = []
    plan = SimpleNamespace(run_key=RUN, scenario=SimpleNamespace(scenario_id="scn-483"))
    monkeypatch.setattr(pipeline, "hold_run", lambda *a: None)
    monkeypatch.setattr(pipeline, "let_go_of_run", lambda *a: None)
    monkeypatch.setattr(pipeline, "provision_environment", lambda *a, **k: {"range_id": RUN})
    monkeypatch.setattr(pipeline, "_start_monitor", lambda *a, **k: None)
    monkeypatch.setattr(pipeline, "unless_killed", lambda conn, key, fn, **k: fn())
    monkeypatch.setattr(pipeline, "mark_run_started", lambda *a: calls.append("start"))
    monkeypatch.setattr(pipeline, "execute_test_cases", lambda *a, **k: calls.append("execute"))
    monkeypatch.setattr(pipeline, "_finish", lambda *a: "failed")
    monkeypatch.setattr(pipeline, "tear_down_environment", lambda *a, **k: (calls.append("teardown") or SimpleNamespace(status="verified", error=None)))
    monkeypatch.setattr(pipeline, "record_cleanup", lambda *a: calls.append("cleanup"))
    monkeypatch.setattr(pipeline, "generate_and_store_attack_footprint", lambda *a: calls.append("persist"))
    pipeline.run_pipeline(object(), plan, object())
    assert calls == ["start", "execute", "teardown", "cleanup", "persist"]


def test_failed_snapshot_write_does_not_turn_completed_run_into_error(monkeypatch):
    from types import SimpleNamespace
    from ocmer.services import run_pipeline as pipeline

    calls = []
    plan = SimpleNamespace(run_key=RUN, scenario=SimpleNamespace(scenario_id="scn-483"))
    monkeypatch.setattr(pipeline, "hold_run", lambda *a: None)
    monkeypatch.setattr(pipeline, "let_go_of_run", lambda *a: None)
    monkeypatch.setattr(pipeline, "provision_environment", lambda *a, **k: {"range_id": RUN})
    monkeypatch.setattr(pipeline, "_start_monitor", lambda *a, **k: None)
    monkeypatch.setattr(pipeline, "unless_killed", lambda conn, key, fn, **k: fn())
    monkeypatch.setattr(pipeline, "mark_run_started", lambda *a: None)
    monkeypatch.setattr(pipeline, "execute_test_cases", lambda *a, **k: None)
    monkeypatch.setattr(pipeline, "_finish", lambda *a: "passed")
    monkeypatch.setattr(pipeline, "tear_down_environment", lambda *a, **k: SimpleNamespace(status="verified", error=None))
    monkeypatch.setattr(pipeline, "record_cleanup", lambda *a: calls.append("cleanup"))

    def bad_write(*a):
        calls.append("attempted")
        raise OSError("Disk unavailable")
    monkeypatch.setattr(pipeline, "generate_and_store_attack_footprint", bad_write)
    pipeline.run_pipeline(object(), plan, object())
    assert calls == ["cleanup", "attempted"]


def test_a_run_with_no_cleanup_or_no_test_cases_says_so(scenario):
    state, folder = scenario
    state["run"] = run_detail(cleanup=None)
    assert "run_cleanup_not_recorded" in generate(state, folder).missing_evidence
    state["run"] = run_detail(results=())
    assert "no_test_cases" in generate(state, folder).missing_evidence


def test_a_snapshot_copied_from_another_run_is_rejected_on_read(scenario):
    state, folder = scenario
    # A whole, consistent snapshot of another run, copied into this run's folder.
    state["run"], state["analysis"] = run_detail(OTHER), analyzed(OTHER)
    other = repository.generate_and_store_attack_footprint(object(), OTHER, data_dir=folder)
    target = folder / "runs" / RUN / "attack_footprint.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(other.model_dump_json(exclude_computed_fields=True), encoding="utf-8")
    state["run"] = run_detail()
    with pytest.raises(repository.InvalidStoredFootprint, match="different run"):
        repository.get_stored_attack_footprint(object(), RUN, data_dir=folder)


def test_a_test_case_labelled_complete_without_its_evidence_is_rejected():
    with pytest.raises(ValidationError, match="Incomplete test case telemetry"):
        repository.TestCaseFootprint(
            run_id=RUN, test_case_id="tc-01", test_result="pass", correlations=[],
            attacker_event_count=0, environment_event_count=0, evidence_status="complete",
        )


def test_api_says_which_404_it_is(api):
    client, _, _ = api
    no_run = client.get(f"/api/runs/{OTHER}/attack-footprint/stored")
    no_footprint = client.get(f"/api/runs/{RUN}/attack-footprint/stored")
    assert (no_run.status_code, no_run.json()["detail"]) == (404, f"Run {OTHER} not found")
    assert (no_footprint.status_code, no_footprint.json()["detail"]) == (
        404, f"No attack footprint is saved for run {RUN} yet"
    )


def test_api_unreadable_saved_footprint_is_409_with_what_to_do(api):
    client, _, folder = api
    target = folder / "runs" / RUN / "attack_footprint.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("{ not a footprint", encoding="utf-8")
    response = client.get(f"/api/runs/{RUN}/attack-footprint/stored")
    assert response.status_code == 409
    assert response.json()["detail"] == f"The attack footprint saved for run {RUN} can't be read; generate it again."
    # Generating it again replaces it.
    assert client.post(f"/api/runs/{RUN}/attack-footprint/generate").status_code == 200
    assert client.get(f"/api/runs/{RUN}/attack-footprint/stored").status_code == 200

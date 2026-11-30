"""Epic 4.8.2: real log/API integration + conservative correlation rules."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from ocmer.api.app import app
from ocmer.api.deps import get_conn
from ocmer.config import settings
from ocmer.services.attack_footprint_correlation import (
    CorrelatedAttackFootprint,
    CorrelatedEventPair,
    correlate_attack_footprint,
    get_run_attack_footprint,
)
from ocmer.services.attacker_event_log import AttackerEventLog
from ocmer.services.environment_event_log import EnvironmentEventLog

RUN = "run-482-a"
OTHER = "run-482-b"
T0 = datetime(2026, 11, 29, 18, 0, tzinfo=timezone.utc)
T1 = T0 + timedelta(seconds=3)
T2 = T0 + timedelta(seconds=9)


class FakeResult:
    def __init__(self, exists):
        self.exists = exists

    def fetchone(self):
        return (1,) if self.exists else None


class FakeConn:
    def __init__(self, *runs):
        self.runs = set(runs)

    def execute(self, query, params):
        assert "ocmer.scenario_executions" in query
        assert "WHERE run_key = %s" in query
        return FakeResult(params[0] in self.runs)


@pytest.fixture(autouse=True)
def isolated_data(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)


@pytest.fixture
def api():
    conn = FakeConn(RUN, OTHER)
    app.dependency_overrides[get_conn] = lambda: conn
    try:
        yield TestClient(app), conn
    finally:
        app.dependency_overrides.pop(get_conn, None)


def attack(run=RUN, *, when=T0, tc="tc-01", action="network_connection"):
    return {
        "source": "attacker_execution", "run_id": run, "timestamp": when,
        "test_case_id": tc, "action": action, "detail": "Attempted connection",
    }


def response(run=RUN, *, when=T1, tc="tc-01", outcome="timed_out"):
    event = {
        "event_type": "target_response", "source": "target_probe", "run_id": run,
        "timestamp": when, "test_case_id": tc,
        "target_id": f"ocmer-{run}-linux-target-1", "probe": "tcp://127.0.0.1:22",
        "outcome": outcome,
    }
    if outcome == "responded":
        event["response_time_ms"] = 20.5
    return event


def changed_resource(run=RUN, *, when=T2, tc="tc-01", observed="exited", baseline="running"):
    event = {
        "event_type": "resource_observation", "source": "docker_inspect", "run_id": run,
        "timestamp": when, "test_case_id": tc,
        "target_id": f"ocmer-{run}-linux-target-1", "resource_kind": "container",
        "resource_id": f"ocmer-{run}-linux-target-1", "observed_state": observed,
    }
    if baseline is not None:
        event["baseline_state"] = baseline
        event["baseline_observed_at"] = T0
    return event


def identity(run=RUN):
    return {
        "event_type": "target_identity", "source": "target_probe", "run_id": run,
        "timestamp": T1, "target_id": f"ocmer-{run}-linux-target-1",
        "observed_os_id": "ubuntu", "observed_os_version_id": "24.04",
    }


def recovery(run=RUN, *, recovered=True, tc="tc-01"):
    event = {
        "event_type": "recovery_check", "source": "target_probe", "run_id": run,
        "timestamp": T2, "test_case_id": tc, "resource_id": "tcp://127.0.0.1:22",
        "recovered": recovered,
    }
    if recovered is True:
        event.update({"failure_observed_at": T1, "recovered_at": T2})
    return event


def combine(attacks=(), environments=(), *, run=RUN, **kwargs):
    return correlate_attack_footprint(
        run, attacker_events=attacks, environment_events=environments, **kwargs,
    )


def test_representative_response_and_resource_correlate_with_source_and_timestamps():
    result = combine([attack()], [response(), changed_resource(), identity()])
    assert result.run_id == RUN
    assert len(result.correlations) == 2
    assert result.unmatched_environment_count == 1  # OS identity is context only
    assert result.unmatched_attacker_count == 0
    assert result.correlations[0].attacker_event.source == "attacker_execution"
    assert result.correlations[0].environment_event.source == "target_probe"
    assert result.correlations[0].attacker_event.timestamp == T0
    assert result.correlations[0].environment_event.timestamp == T1
    assert result.correlations[0].time_delta_ms == 3000.0
    assert result.correlations[0].match_basis == "matching_test_case_and_time"
    assert result.correlations[1].environment_event.source == "docker_inspect"
    assert len(result.affected_resources) == 1
    assert result.affected_resources[0].resource_id == f"ocmer-{RUN}-linux-target-1"
    assert result.affected_resources[0].attribution == result.attribution == "unconfirmed"


def test_recovery_retains_derived_duration_not_invented():
    result = combine([attack()], [recovery()])
    assert len(result.correlations) == 1
    assert result.correlations[0].environment_event.recovery_time_ms == 6000
    assert result.affected_resources == []


def test_unconfirmed_recovery_is_excluded():
    result = combine([attack()], [recovery(recovered=None)])
    assert result.correlations == []
    assert result.unmatched_environment_count == 1


def test_unchanged_resource_is_not_linked_or_affected():
    result = combine([attack()], [changed_resource(observed="running")])
    assert result.correlations == []
    assert result.affected_resources == []


def test_missing_resource_baseline_is_not_linked_as_affected():
    result = combine([attack()], [changed_resource(baseline=None)])
    assert result.correlations == []
    assert result.affected_resources == []


def test_same_run_but_different_test_case_is_not_correlated():
    result = combine([attack(tc="tc-01")], [response(tc="tc-02")])
    assert result.correlations == []


def test_environment_event_before_action_is_not_correlated():
    result = combine([attack(when=T2)], [response(when=T1)])
    assert result.correlations == []


def test_event_outside_time_window_is_excluded():
    result = combine([attack()], [response(when=T0 + timedelta(seconds=61))])
    assert result.correlations == []


def test_boundary_of_time_window_is_inclusive():
    result = combine([attack()], [response(when=T0 + timedelta(seconds=60))])
    assert len(result.correlations) == 1


def test_shorter_window_config_is_enforced():
    result = combine([attack()], [response(when=T2)], window_seconds=5)
    assert result.correlations == []


@pytest.mark.parametrize("bad_window", [0, -1, 1.5, True])
def test_invalid_window_rejected(bad_window):
    with pytest.raises(ValueError):
        combine([attack()], [response()], window_seconds=bad_window)


def test_nearest_preceding_action_selected_with_matching_test_case():
    result = combine([attack(), attack(when=T1, action="file_read")], [response(when=T2)])
    assert len(result.correlations) == 1
    assert result.correlations[0].attacker_event.action == "file_read"
    assert result.unmatched_attacker_count == 1


def test_tied_latest_attackers_not_arbitrarily_selected():
    result = combine([attack(), attack(action="file_read")], [response()])
    assert result.correlations == []
    assert result.unmatched_attacker_count == 2


def test_unscoped_environment_with_unique_action_can_be_a_temporal_candidate():
    result = combine([attack()], [response(tc=None)])
    assert len(result.correlations) == 1
    assert result.correlations[0].match_basis == "unique_preceding_action_and_time"
    assert result.correlations[0].attribution == "unconfirmed"


def test_unscoped_environment_with_multiple_actions_is_ambiguous_and_excluded():
    result = combine([attack(), attack(when=T1)], [response(when=T2, tc=None)])
    assert result.correlations == []


def test_scoped_environment_cannot_match_attacker_without_test_case():
    result = combine([attack(tc=None)], [response(tc="tc-01")])
    assert result.correlations == []


def test_cross_run_attacker_rejected():
    with pytest.raises(ValidationError, match="another run"):
        combine([attack(OTHER)], [response()])


def test_cross_run_environment_rejected():
    with pytest.raises(ValidationError, match="another run"):
        combine([attack()], [response(OTHER)])


def test_foreign_docker_target_is_not_linked_even_if_run_field_matches():
    event = changed_resource()
    event["target_id"] = f"ocmer-{OTHER}-linux-target-1"
    event["resource_id"] = event["target_id"]
    result = combine([attack()], [event])
    assert result.correlations == []
    assert result.affected_resources == []


def test_unsupported_action_rejected_directly():
    with pytest.raises(ValidationError):
        combine([attack(action="confirmed_exploit")], [response()])


def test_unsupported_environment_event_type_rejected_directly():
    event = response()
    event["event_type"] = "imagined_impact"
    with pytest.raises(ValidationError):
        combine([attack()], [event])


def test_correlated_pair_cannot_claim_confirmed_attribution():
    link = combine([attack()], [response()]).correlations[0]
    with pytest.raises(ValidationError):
        CorrelatedEventPair(**{**link.model_dump(exclude_computed_fields=True), "attribution": "confirmed"})


def test_cannot_fabricate_latency_or_delta():
    link = combine([attack()], [response()]).correlations[0]
    with pytest.raises(ValidationError, match="derived"):
        CorrelatedEventPair(**{**link.model_dump(exclude_computed_fields=True), "time_delta_ms": 1.0})


def test_empty_run_never_invents_correlation_or_timing():
    result = combine()
    assert result.correlations == []
    assert result.first_correlated_at is None
    assert result.last_correlated_at is None
    assert result.affected_resources == []
    assert result.unmatched_attacker_count == result.unmatched_environment_count == 0


def test_environment_only_run_has_no_correlations_even_for_changed_resource():
    result = combine(environments=[response(), changed_resource()])
    assert result.correlations == []
    assert result.affected_resources == []
    assert result.environment_event_count == 2


def test_footprint_model_rejects_cross_run_pair():
    link = combine([attack()], [response()]).correlations[0]
    with pytest.raises(ValidationError):
        CorrelatedAttackFootprint(
            run_id=OTHER, correlations=[link], attacker_event_count=1,
            environment_event_count=1, unmatched_attacker_count=0,
            unmatched_environment_count=0, correlation_window_seconds=60,
        )


def test_api_reads_persisted_jsonl_and_keeps_evidence_and_sources(api):
    client, _ = api
    AttackerEventLog(RUN).append(attack())
    EnvironmentEventLog(RUN).append(response())
    EnvironmentEventLog(RUN).append(changed_resource())
    EnvironmentEventLog(RUN).append(identity())
    reply = client.get(f"/api/runs/{RUN}/attack-footprint")
    assert reply.status_code == 200, reply.text
    data = reply.json()
    assert data["run_id"] == RUN
    assert len(data["correlations"]) == 2
    assert data["attacker_event_count"] == 1
    assert data["environment_event_count"] == 3
    assert data["unmatched_environment_count"] == 1
    assert data["correlations"][0]["attacker_event"]["source"] == "attacker_execution"
    assert data["correlations"][0]["environment_event"]["source"] == "target_probe"
    assert data["correlations"][0]["environment_event"]["timestamp"].startswith("2026-11-29T18:00:03")
    assert len(data["affected_resources"]) == 1
    assert data["attribution"] == "unconfirmed"


def test_api_filters_foreign_run_lines_from_both_logs(api):
    client, _ = api
    AttackerEventLog(RUN).append(attack())
    EnvironmentEventLog(RUN).append(response())
    with AttackerEventLog(RUN).path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(attack(OTHER), default=str) + "\n")
    with EnvironmentEventLog(RUN).path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(response(OTHER), default=str) + "\n")
    reply = client.get(f"/api/runs/{RUN}/attack-footprint")
    assert reply.status_code == 200
    data = reply.json()
    assert data["attacker_event_count"] == 1
    assert data["environment_event_count"] == 1
    assert len(data["correlations"]) == 1
    assert all(link["run_id"] == RUN for link in data["correlations"])


def test_api_unknown_run_404_even_with_orphaned_logs(api):
    client, _ = api
    unknown = "run-482-orphan"
    AttackerEventLog(unknown).append(attack(unknown))
    EnvironmentEventLog(unknown).append(response(unknown))
    reply = client.get(f"/api/runs/{unknown}/attack-footprint")
    assert reply.status_code == 404


def test_api_no_attacker_events_does_not_invent_impact(api):
    client, _ = api
    EnvironmentEventLog(RUN).append(response())
    reply = client.get(f"/api/runs/{RUN}/attack-footprint")
    assert reply.status_code == 200
    assert reply.json()["correlations"] == []
    assert reply.json()["environment_event_count"] == 1
    assert reply.json()["affected_resources"] == []


def test_api_unsupported_logged_attacker_action_is_ignored(api):
    client, _ = api
    log = AttackerEventLog(RUN)
    log.path.parent.mkdir(parents=True, exist_ok=True)
    with log.path.open("w", encoding="utf-8") as stream:
        stream.write(json.dumps({"run_id": RUN, "timestamp": T0.isoformat(), "test_case_id": "tc-01", "action": "not_supported"}) + "\n")
    EnvironmentEventLog(RUN).append(response())
    reply = client.get(f"/api/runs/{RUN}/attack-footprint")
    assert reply.status_code == 200
    assert reply.json()["attacker_event_count"] == 0
    assert reply.json()["correlations"] == []


def test_service_checks_db_before_reading_events():
    with pytest.raises(Exception) as error:
        get_run_attack_footprint(FakeConn(OTHER), RUN)
    assert "not found" in str(error.value).lower()


def test_routine_liveness_check_is_not_paired_with_an_attack():
    # The review's case: an exploit, then the collector's own /bin/true answering 5 s later.
    target = f"ocmer-{RUN}-linux-target-1"
    liveness = {
        "event_type": "target_response", "source": "target_probe", "run_id": RUN,
        "timestamp": T0 + timedelta(seconds=5), "test_case_id": None, "target_id": target,
        "probe": f"docker-exec://{target}/bin/true", "outcome": "responded", "response_time_ms": 390.0,
    }
    result = combine([attack(action="exploit_attempt")], [liveness])
    assert result.correlations == []
    assert result.unmatched_environment_count == 1


def test_a_test_cases_own_answered_probe_is_still_paired():
    result = combine([attack()], [response(outcome="responded")])
    assert len(result.correlations) == 1
    assert result.correlations[0].match_basis == "matching_test_case_and_time"

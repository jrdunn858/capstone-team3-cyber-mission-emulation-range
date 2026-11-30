"""Epic 4.8.1: contract and safety tests (no DB/Docker required)."""

from datetime import datetime, timezone, timedelta

import pytest
from pydantic import ValidationError

from ocmer.api.schemas.runs import AttackerEvent
from ocmer.services.attack_footprint import (
    AttackFootprint,
    CorrelationCandidate,
    ObservedResourceChange,
    build_attack_footprint_outline,
)

RUN = "run-20261129-180012-216507"
OTHER = "run-20261129-180100-654321"
T0 = datetime(2026, 11, 29, 18, 0, tzinfo=timezone.utc)
T1 = T0 + timedelta(seconds=3)
T2 = T0 + timedelta(seconds=6)


def attacker(run_id=RUN, *, action="network_connection", timestamp=T0, test_case_id="tc-02"):
    return {
        "source": "attacker_execution",
        "run_id": run_id,
        "timestamp": timestamp,
        "action": action,
        "test_case_id": test_case_id,
    }


def response(run_id=RUN, *, outcome="responded", timestamp=T1, test_case_id="tc-02"):
    return {
        "event_type": "target_response", "source": "target_probe",
        "run_id": run_id, "timestamp": timestamp,
        "target_id": f"ocmer-{run_id}-linux-target-1", "test_case_id": test_case_id,
        "probe": "tcp://127.0.0.1:22", "outcome": outcome,
        "response_time_ms": 10.2 if outcome == "responded" else None,
    }


def observation(run_id=RUN, *, baseline="running", observed="exited", timestamp=T2):
    return {
        "event_type": "resource_observation", "source": "docker_inspect",
        "run_id": run_id, "timestamp": timestamp,
        "target_id": f"ocmer-{run_id}-linux-target-1",
        "resource_kind": "container", "resource_id": f"ocmer-{run_id}-linux-target-1",
        "observed_state": observed,
        "baseline_state": baseline,
        "baseline_observed_at": T0,
    }


def identity(run_id=RUN):
    return {
        "event_type": "target_identity", "source": "target_probe",
        "run_id": run_id, "timestamp": T0,
        "target_id": f"ocmer-{run_id}-linux-target-1",
        "observed_os_id": "ubuntu", "observed_os_version_id": "24.04",
    }


def recovery(run_id=RUN, *, recovered=True):
    payload = {
        "event_type": "recovery_check", "source": "target_probe",
        "run_id": run_id, "timestamp": T2,
        "resource_id": "tcp://127.0.0.1:22", "recovered": recovered,
        "failure_observed_at": T0,
    }
    if recovered:
        payload["recovered_at"] = T2
    return payload


def build(attacks=(), env=(), run=RUN):
    return build_attack_footprint_outline(run, attacker_events=attacks, environment_events=env)


def test_same_run_events_eligible_as_candidates():
    footprint = build([attacker()], [response(), observation()])
    assert len(footprint.attacker_events) == 1
    assert [e.event_type for e in footprint.correlation_candidates] == [
        "target_response", "resource_observation"
    ]
    assert all(e.run_id == RUN for e in footprint.correlation_candidates)
    assert all(e.attribution == "unconfirmed" for e in footprint.correlation_candidates)
    assert footprint.attribution == "unconfirmed"


def test_one_observed_change_is_represented_with_actual_baseline_and_timing():
    footprint = build([attacker()], [observation()])
    changed = footprint.affected_resources
    assert len(changed) == 1
    assert changed[0].resource_id == f"ocmer-{RUN}-linux-target-1"
    assert changed[0].baseline_state == "running"
    assert changed[0].observed_state == "exited"
    assert changed[0].baseline_observed_at == T0
    assert changed[0].observed_at == T2
    assert changed[0].attribution == "unconfirmed"


def test_timing_is_derived_from_event_timestamps_not_guessed():
    footprint = build([attacker()], [response(), observation()])
    assert footprint.first_observed_at == T0
    assert footprint.last_observed_at == T2
    assert footprint.first_attacker_at == T0
    assert footprint.last_attacker_at == T0


def test_no_events_produce_no_fake_window_or_impact():
    footprint = build()
    assert footprint.first_observed_at is None
    assert footprint.last_observed_at is None
    assert footprint.first_attacker_at is None
    assert footprint.last_attacker_at is None
    assert footprint.correlation_candidates == []
    assert footprint.affected_resources == []


@pytest.mark.parametrize("bad_run", [OTHER, "", "wrong", "run-"])
def test_wrong_or_invalid_run_id_rejected(bad_run):
    with pytest.raises((ValueError, ValidationError)):
        build([attacker()], [response()], run=bad_run)


def test_attacker_from_other_run_rejected():
    with pytest.raises(ValidationError, match="another run"):
        build([attacker(OTHER)], [response()])


def test_environment_from_other_run_rejected():
    with pytest.raises(ValidationError, match="another run"):
        build([attacker()], [response(OTHER)])


def test_mixed_run_batches_rejected_instead_of_merged():
    with pytest.raises(ValidationError, match="another run"):
        build([attacker(), attacker(OTHER)])


@pytest.mark.parametrize("unknown_type", ["shell_exec", "arbitrary_attack", "", None])
def test_unsupported_attacker_actions_are_rejected(unknown_type):
    with pytest.raises(ValidationError):
        build([attacker(action=unknown_type)])


def test_untrusted_mapping_requires_attacker_source():
    bad = attacker()
    del bad["source"]
    with pytest.raises(ValidationError):
        build([bad])


def test_unsupported_environment_type_rejected():
    bad = response()
    bad["event_type"] = "confirmed_compromise"
    with pytest.raises(ValidationError):
        build([attacker()], [bad])


def test_identity_only_context_not_impact_candidate():
    footprint = build([attacker()], [identity()])
    assert len(footprint.environment_events) == 1
    assert footprint.correlation_candidates == []
    assert footprint.affected_resources == []


def test_unchanged_resource_not_affected():
    footprint = build([attacker()], [observation(observed="running")])
    assert footprint.affected_resources == []
    assert footprint.correlation_candidates == []


def test_resource_without_baseline_not_affected():
    e = observation()
    e["baseline_state"] = None
    e["baseline_observed_at"] = None
    footprint = build([attacker()], [e])
    assert footprint.affected_resources == []
    assert footprint.correlation_candidates == []


def test_unconfirmed_recovery_has_no_candidate_or_duration():
    r = recovery(recovered=None)
    footprint = build([attacker()], [r])
    assert footprint.correlation_candidates == []
    assert footprint.environment_events[0].recovery_time_ms is None


def test_confirmed_recovery_is_candidate_but_not_causal_proof():
    footprint = build([attacker()], [recovery()])
    assert len(footprint.correlation_candidates) == 1
    assert footprint.environment_events[0].recovery_time_ms == 6000
    assert footprint.attribution == "unconfirmed"


def test_failed_recovery_is_a_candidate_without_fabricated_duration():
    footprint = build([attacker()], [recovery(recovered=False)])
    assert len(footprint.correlation_candidates) == 1
    assert footprint.environment_events[0].recovery_time_ms is None


def test_failed_response_has_no_response_time():
    footprint = build([attacker()], [response(outcome="timed_out")])
    assert len(footprint.correlation_candidates) == 1
    assert footprint.environment_events[0].response_time_ms is None


def test_inconsistent_response_measurement_rejected():
    invalid = response(outcome="unreachable")
    invalid["response_time_ms"] = 123
    with pytest.raises(ValidationError):
        build([attacker()], [invalid])


def test_attack_does_not_automatically_confirm_impact():
    footprint = build([attacker(action="exploit_attempt")], [response(), observation()])
    assert footprint.attribution == "unconfirmed"
    assert len(footprint.affected_resources) == 1
    with pytest.raises(ValidationError):
        AttackFootprint(run_id=RUN, attribution="confirmed")


def test_affected_resource_cannot_be_fabricated_directly():
    with pytest.raises(ValidationError):
        ObservedResourceChange(
            run_id=RUN, resource_kind="container", resource_id="x",
            baseline_state="running", observed_state="running",
            baseline_observed_at=T0, observed_at=T1, source="docker_inspect",
        )


def test_candidate_cannot_claim_confirmation():
    with pytest.raises(ValidationError):
        CorrelationCandidate(run_id=RUN, timestamp=T1, event_type="target_response", attribution="confirmed")


def test_api_attacker_event_can_be_used_without_invented_fields():
    api_event = AttackerEvent(run_id=RUN, timestamp=T0, action="file_read", test_case_id="tc-02", detail="Read file")
    footprint = build([api_event], [response()])
    assert footprint.attacker_events[0].source == "attacker_execution"
    assert footprint.attacker_events[0].action == "file_read"


def test_serialization_contains_resources_times_and_candidate_attribution():
    footprint = build([attacker()], [response(), observation()])
    payload = footprint.model_dump(mode="json")
    assert payload["run_id"] == RUN
    assert payload["first_observed_at"].startswith("2026-11-29T18:00")
    assert payload["affected_resources"][0]["attribution"] == "unconfirmed"
    assert len(payload["correlation_candidates"]) == 2
    assert payload["environment_events"][1]["change_detected"] is True


def test_model_copy_bypass_cannot_launder_cross_run_event():
    from ocmer.services.attacker_events import AttackerEventInput
    good = AttackerEventInput.model_validate(attacker())
    bad = good.model_copy(update={"run_id": OTHER})
    with pytest.raises(ValidationError, match="another run"):
        build([bad], [response()])


def test_invalid_target_event_timestamps_rejected():
    bad = response()
    bad["timestamp"] = "yesterday"
    with pytest.raises(ValidationError):
        build([attacker()], [bad])


def test_schema_rejects_extra_claim_fields():
    with pytest.raises(ValidationError):
        AttackFootprint(run_id=RUN, attacker_events=[], environment_events=[], confirmed_attack=True)


def test_environment_only_run_has_no_correlation_candidates():
    footprint = build(env=[response(), observation(), identity()])
    assert len(footprint.environment_events) == 3
    assert footprint.correlation_candidates == []
    # Still show observed changes, but do not attribute them to an attacker.
    assert len(footprint.affected_resources) == 1
    assert footprint.affected_resources[0].attribution == "unconfirmed"


def test_a_routine_liveness_check_is_context_not_a_candidate():
    # The collector's own check at the start and end of every run: no test case, and it answered.
    liveness = response(test_case_id=None)
    refused = response(test_case_id=None, outcome="connection_refused", timestamp=T2)
    footprint = build([attacker()], [liveness, refused])
    assert len(footprint.environment_events) == 2
    assert [candidate.timestamp for candidate in footprint.correlation_candidates] == [T2]

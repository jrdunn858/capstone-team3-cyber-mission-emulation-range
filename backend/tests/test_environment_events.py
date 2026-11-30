"""Epic 4.7.1 acceptance tests: target observations must not invent data."""

from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from ocmer.services.environment_events import (
    RecoveryCheckEvent,
    ResourceObservationEvent,
    TargetIdentityEvent,
    TargetResponseEvent,
    validate_environment_event,
)

T0 = datetime(2026, 11, 25, 10, 0, tzinfo=timezone.utc)
BASE = {"run_id": "run-20261125-example", "timestamp": T0, "test_case_id": "tc-01"}


def test_471_target_identity_uses_observed_values():
    event = TargetIdentityEvent(**BASE, observed_os_id="ubuntu", observed_os_version_id="24.04")
    assert event.run_id == BASE["run_id"]
    assert event.timestamp == T0
    assert event.event_type == "target_identity"
    assert event.observed_os_version_id == "24.04"
    assert "environment_config" not in event.model_dump()


def test_471_valid_target_response_with_measured_latency():
    event = TargetResponseEvent(
        **BASE, probe="tcp://target:22", outcome="responded", response_time_ms=12.5
    )
    assert event.response_time_ms == 12.5
    assert event.test_case_id == "tc-01"


def test_471_timeout_has_no_fabricated_response_time():
    event = TargetResponseEvent(**BASE, probe="tcp://target:22", outcome="timed_out")
    assert event.response_time_ms is None
    assert event.http_status_code is None


@pytest.mark.parametrize("outcome", ["timed_out", "unreachable", "connection_refused"])
def test_471_no_response_cannot_claim_latency(outcome):
    with pytest.raises(ValidationError, match="cannot report response measurements"):
        TargetResponseEvent(**BASE, probe="tcp://target:22", outcome=outcome, response_time_ms=10)


def test_471_no_response_cannot_claim_http_status():
    with pytest.raises(ValidationError, match="cannot report response measurements"):
        TargetResponseEvent(**BASE, probe="https://target", outcome="timed_out", http_status_code=200)


def test_471_responded_requires_a_real_latency_measurement():
    with pytest.raises(ValidationError, match="requires a measured"):
        TargetResponseEvent(**BASE, probe="tcp://target:22", outcome="responded")


@pytest.mark.parametrize("bad", [-1, float("inf"), float("nan")])
def test_471_invalid_response_latency_rejected(bad):
    with pytest.raises(ValidationError):
        TargetResponseEvent(**BASE, probe="tcp://target:22", outcome="responded", response_time_ms=bad)


def test_471_confirmed_recovery_calculates_duration():
    event = RecoveryCheckEvent(
        **{**BASE, "timestamp": T0 + timedelta(seconds=8)},
        source="target_probe",
        resource_id="service:sshd",
        recovered=True,
        failure_observed_at=T0,
        recovered_at=T0 + timedelta(seconds=5),
    )
    assert event.recovery_time_ms == 5000
    assert event.model_dump()["recovery_time_ms"] == 5000


def test_471_unconfirmed_recovery_cannot_have_measured_duration():
    event = RecoveryCheckEvent(
        **BASE, source="target_probe", resource_id="service:sshd", recovered=None
    )
    assert event.recovery_time_ms is None
    with pytest.raises(ValidationError):
        RecoveryCheckEvent(
            **BASE,
            source="target_probe",
            resource_id="service:sshd",
            recovered=False,
            failure_observed_at=T0,
            recovered_at=T0,
        )


def test_471_recovery_cannot_claim_success_without_observed_times():
    with pytest.raises(ValidationError, match="requires failure and recovery"):
        RecoveryCheckEvent(
            **BASE, source="janitor_report", resource_id="file:/etc/ssh/sshd_config", recovered=True
        )


def test_471_recovery_time_is_derived_not_user_supplied():
    with pytest.raises(ValidationError):
        RecoveryCheckEvent(
            **BASE, source="target_probe", resource_id="service:sshd", recovered=None,
            recovery_time_ms=3000,
        )


def test_471_observed_resource_without_baseline_has_unknown_change():
    event = ResourceObservationEvent(
        **BASE, source="docker_inspect", resource_kind="container",
        resource_id="ocmer-run-20261125-example-linux-target-1", observed_state="running"
    )
    assert event.change_detected is None


def test_471_resource_change_computed_from_two_observations():
    event = ResourceObservationEvent(
        **BASE, source="janitor_report", resource_kind="file",
        resource_id="/etc/ssh/sshd_config", observed_state="modified",
        baseline_state="unchanged", baseline_observed_at=T0 - timedelta(minutes=1),
    )
    assert event.change_detected is True
    assert event.model_dump()["change_detected"] is True


def test_471_missing_baseline_timestamp_rejected():
    with pytest.raises(ValidationError, match="must appear together"):
        ResourceObservationEvent(
            **BASE, source="janitor_report", resource_kind="file",
            resource_id="/tmp/example", observed_state="present", baseline_state="absent",
        )


def test_471_docker_stats_measurement_allowed_only_with_provenance():
    event = ResourceObservationEvent(
        **BASE, source="docker_stats", resource_kind="container", resource_id="target-1",
        observed_state="running", cpu_percent=6.2, memory_mb=42.0
    )
    assert event.cpu_percent == 6.2
    with pytest.raises(ValidationError, match="require docker_stats evidence"):
        ResourceObservationEvent(
            **BASE, source="janitor_report", resource_kind="container", resource_id="target-1",
            observed_state="running", cpu_percent=6.2,
        )


@pytest.mark.parametrize("removed", ["run_id", "timestamp", "observed_os_id"])
def test_471_missing_required_identity_fields_rejected(removed):
    payload = {**BASE, "observed_os_id": "ubuntu"}
    payload.pop(removed)
    with pytest.raises(ValidationError):
        TargetIdentityEvent(**payload)


@pytest.mark.parametrize("bad_run_id", ["", "   ", "Run-123", "run 123", "../run-123", "-run-123"])
def test_471_invalid_run_ids_rejected(bad_run_id):
    with pytest.raises(ValidationError):
        TargetIdentityEvent(**{**BASE, "run_id": bad_run_id}, observed_os_id="ubuntu")


def test_471_any_id_the_database_accepts_is_a_run_id():
    # Run IDs follow the range ID rule (migration 0004), as the attacker event log does (5.3.2).
    event = TargetIdentityEvent(**{**BASE, "run_id": "demo-0001"}, observed_os_id="ubuntu")
    assert event.run_id == "demo-0001"


def test_471_naive_timestamp_rejected():
    with pytest.raises(ValidationError):
        TargetIdentityEvent(
            **{**BASE, "timestamp": datetime(2026, 11, 25, 10)}, observed_os_id="ubuntu"
        )


def test_471_extra_guessed_measurements_rejected():
    with pytest.raises(ValidationError):
        TargetIdentityEvent(**BASE, observed_os_id="ubuntu", measured_failure_rate=0.5)


def test_471_discriminated_event_validation():
    event = validate_environment_event({
        **BASE, "event_type": "target_response", "source": "target_probe",
        "probe": "tcp://target:22", "outcome": "connection_refused",
    })
    assert isinstance(event, TargetResponseEvent)
    assert event.response_time_ms is None
    with pytest.raises(ValidationError):
        validate_environment_event({**BASE, "event_type": "not_a_kind"})


def test_471_multiple_runs_remain_distinguishable():
    first = TargetIdentityEvent(**BASE, observed_os_id="ubuntu", observed_os_version_id="24.04")
    second = TargetIdentityEvent(
        **{**BASE, "run_id": "run-20261125-second"},
        observed_os_id="ubuntu", observed_os_version_id="22.04"
    )
    assert first.run_id != second.run_id
    assert first.observed_os_version_id != second.observed_os_version_id


@pytest.mark.parametrize(
    ("failure", "recovered", "observed"),
    [
        (5, 0, 8),  # recovered before the failure was seen
        (0, 9, 8),  # recovered after the check that reports it
    ],
)
def test_471_recovery_times_out_of_order_are_rejected(failure, recovered, observed):
    with pytest.raises(ValidationError, match="observation order"):
        RecoveryCheckEvent(
            **{**BASE, "timestamp": T0 + timedelta(seconds=observed)},
            source="target_probe",
            resource_id="service:sshd",
            recovered=True,
            failure_observed_at=T0 + timedelta(seconds=failure),
            recovered_at=T0 + timedelta(seconds=recovered),
        )

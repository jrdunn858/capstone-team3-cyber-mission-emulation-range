"""Epic 4.7.1: schema for observations of the *actual* target environment.

These events describe evidence collected from a running target, Docker, or
Janitor; they are not constructed from a scenario's requested environment
settings. Collection and persistence are separate follow-up work (4.7.2).

Measured durations and resource changes must not be guessed. In particular,
recovery duration and baseline differences are derived from observed inputs.
"""

from __future__ import annotations

from datetime import datetime, timezone
from enum import StrEnum
from typing import Annotated, Literal, Mapping, Any

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    TypeAdapter,
    computed_field,
    field_validator,
    model_validator,
)

from ocmer.services.run_keys import is_valid_run_key


class EnvironmentEventType(StrEnum):
    TARGET_IDENTITY = "target_identity"
    TARGET_RESPONSE = "target_response"
    RECOVERY_CHECK = "recovery_check"
    RESOURCE_OBSERVATION = "resource_observation"


class ResponseOutcome(StrEnum):
    RESPONDED = "responded"
    CONNECTION_REFUSED = "connection_refused"
    TIMED_OUT = "timed_out"
    UNREACHABLE = "unreachable"


class EnvironmentEventBase(BaseModel):
    """Fields common to every observation, with no implied measurements."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    run_id: str = Field(min_length=1)
    timestamp: AwareDatetime
    test_case_id: str | None = Field(default=None, min_length=1)
    target_id: str | None = Field(default=None, min_length=1)

    @field_validator("run_id")
    @classmethod
    def valid_run_key(cls, value: str) -> str:
        if not is_valid_run_key(value) or len(value) <= len("run-"):
            raise ValueError("A valid run ID starting with 'run-' is required")
        return value

    @field_validator("timestamp")
    @classmethod
    def utc_timestamp(cls, value: datetime) -> datetime:
        return value.astimezone(timezone.utc)


class TargetIdentityEvent(EnvironmentEventBase):
    """Identity read from the running target, e.g. /etc/os-release.

    Observed OS values must not be copied from scenario.environment_config.
    """

    event_type: Literal[EnvironmentEventType.TARGET_IDENTITY] = EnvironmentEventType.TARGET_IDENTITY
    source: Literal["target_probe"] = "target_probe"
    observed_os_id: str = Field(min_length=1)
    observed_os_version_id: str | None = Field(default=None, min_length=1)


class TargetResponseEvent(EnvironmentEventBase):
    """Result of a real probe (TCP/HTTP or command-based service check).

    response_time_ms means time until an actual response, *not* a timeout
    duration. A timed-out/unreachable/refused probe has no response-time
    measurement. An HTTP status code needs an actual response.
    """

    event_type: Literal[EnvironmentEventType.TARGET_RESPONSE] = EnvironmentEventType.TARGET_RESPONSE
    source: Literal["target_probe"] = "target_probe"
    probe: str = Field(min_length=1, description="Actual probe target, e.g. tcp://target:22")
    outcome: ResponseOutcome
    response_time_ms: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    http_status_code: int | None = Field(default=None, ge=100, le=599)

    @model_validator(mode="after")
    def observed_response_required(self) -> TargetResponseEvent:
        if self.outcome == ResponseOutcome.RESPONDED:
            if self.response_time_ms is None:
                raise ValueError("A responded probe requires a measured response_time_ms")
        elif self.response_time_ms is not None or self.http_status_code is not None:
            raise ValueError("A probe without a response cannot report response measurements")
        return self


class RecoveryCheckEvent(EnvironmentEventBase):
    """Recovery determined by an observed re-check, not an expected time.

    The duration is calculated from timestamps of a failure and confirmed
    recovery; a failed or unknown recovery check cannot claim a duration.
    """

    event_type: Literal[EnvironmentEventType.RECOVERY_CHECK] = EnvironmentEventType.RECOVERY_CHECK
    source: Literal["target_probe", "janitor_report"]
    resource_id: str = Field(min_length=1)
    recovered: bool | None = None  # None = not established by observation
    failure_observed_at: AwareDatetime | None = None
    recovered_at: AwareDatetime | None = None

    @model_validator(mode="after")
    def consistent_recovery(self) -> RecoveryCheckEvent:
        if self.recovered is True:
            if self.failure_observed_at is None or self.recovered_at is None:
                raise ValueError("Confirmed recovery requires failure and recovery observations")
            if not (self.failure_observed_at <= self.recovered_at <= self.timestamp):
                raise ValueError("Recovery timestamps must be in observation order")
        else:
            if self.recovered_at is not None:
                raise ValueError("Unconfirmed recovery cannot include recovered_at")
            if self.recovered is False and self.failure_observed_at is None:
                raise ValueError("A failed recovery check needs an observed failure")
            if self.failure_observed_at is not None and self.failure_observed_at > self.timestamp:
                raise ValueError("Failure observation cannot occur after event timestamp")
        return self

    @computed_field(return_type=float | None)
    @property
    def recovery_time_ms(self) -> float | None:
        if self.recovered is not True:
            return None
        assert self.failure_observed_at is not None and self.recovered_at is not None
        return (self.recovered_at - self.failure_observed_at).total_seconds() * 1000


class ResourceObservationEvent(EnvironmentEventBase):
    """Observed resource state, optionally compared to an *observed* baseline.

    Baseline state must come from a prior target/Janitor/Docker inspection,
    never from the scenario's desired state. Without that observation the
    change_detected field remains null (unknown), not False.
    """

    event_type: Literal[EnvironmentEventType.RESOURCE_OBSERVATION] = EnvironmentEventType.RESOURCE_OBSERVATION
    source: Literal["target_probe", "docker_inspect", "docker_stats", "janitor_report"]
    resource_kind: Literal["container", "file", "process", "service", "network"]
    resource_id: str = Field(min_length=1)
    observed_state: str = Field(min_length=1)
    baseline_state: str | None = Field(default=None, min_length=1)
    baseline_observed_at: AwareDatetime | None = None
    cpu_percent: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    memory_mb: float | None = Field(default=None, ge=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def consistent_resource_measurements(self) -> ResourceObservationEvent:
        if (self.baseline_state is None) != (self.baseline_observed_at is None):
            raise ValueError("Baseline state and its observation timestamp must appear together")
        if self.baseline_observed_at is not None and self.baseline_observed_at > self.timestamp:
            raise ValueError("Baseline observation cannot be later than the current observation")
        if (self.cpu_percent is not None or self.memory_mb is not None) and self.source != "docker_stats":
            raise ValueError("CPU and memory measurements require docker_stats evidence")
        return self

    @computed_field(return_type=bool | None)
    @property
    def change_detected(self) -> bool | None:
        if self.baseline_state is None:
            return None
        return self.baseline_state != self.observed_state


EnvironmentEvent = Annotated[
    TargetIdentityEvent | TargetResponseEvent | RecoveryCheckEvent | ResourceObservationEvent,
    Field(discriminator="event_type"),
]

EVENT_ADAPTER: TypeAdapter[EnvironmentEvent] = TypeAdapter(EnvironmentEvent)


def validate_environment_event(payload: Mapping[str, Any]) -> EnvironmentEvent:
    """Validate a complete event, rejecting extra or inconsistent measurements."""
    return EVENT_ADAPTER.validate_python(dict(payload))

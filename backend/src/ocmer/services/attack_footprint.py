"""Epic 4.8.1: define the attack-footprint and correlation-candidate contract.

This module does NOT correlate attacker actions with observed effects or claim
causality. 4.8.2 will make evidence-backed links using these run-scoped data.

Source contracts:
* AttackerEventInput / AttackerAction (4.4)
* EnvironmentEvent discriminated union (4.7.1)
* EnvironmentEventLog (4.7.2), accessible separately by run (4.7.3)

A matching run ID is a necessary, not sufficient, condition for correlation.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Iterable, Literal, Mapping

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    computed_field,
    field_validator,
    model_validator,
)

from ocmer.api.schemas.runs import AttackerEvent
from ocmer.services.attacker_events import AttackerEventInput
from ocmer.services.event_log import is_run_id
from ocmer.services.environment_events import (
    EnvironmentEvent,
    EnvironmentEventType,
    RecoveryCheckEvent,
    ResourceObservationEvent,
    ResponseOutcome,
    TargetResponseEvent,
    validate_environment_event,
)


class CorrelationCandidate(BaseModel):
    """An observed environment event worth comparing against attacker actions.

    This is NOT a matched pair and NOT confirmation of an attack's impact.
    Identity and unchanged/unknown resource observations remain useful context
    in ``AttackFootprint.environment_events`` but are not impact candidates.
    """

    model_config = ConfigDict(extra="forbid")

    run_id: str
    timestamp: AwareDatetime
    event_type: Literal[
        EnvironmentEventType.TARGET_RESPONSE,
        EnvironmentEventType.RECOVERY_CHECK,
        EnvironmentEventType.RESOURCE_OBSERVATION,
    ]
    test_case_id: str | None = None
    target_id: str | None = None
    resource_id: str | None = None
    attribution: Literal["unconfirmed"] = "unconfirmed"


class ObservedResourceChange(BaseModel):
    """An observed state change, not proof that an attacker caused it."""

    model_config = ConfigDict(extra="forbid")

    run_id: str
    test_case_id: str | None = None
    target_id: str | None = None
    resource_kind: Literal["container", "file", "process", "service", "network"]
    resource_id: str
    baseline_state: str
    observed_state: str
    baseline_observed_at: AwareDatetime
    observed_at: AwareDatetime
    source: Literal["target_probe", "docker_inspect", "docker_stats", "janitor_report"]
    attribution: Literal["unconfirmed"] = "unconfirmed"

    @model_validator(mode="after")
    def require_real_change(self) -> ObservedResourceChange:
        if self.baseline_state == self.observed_state:
            raise ValueError("Affected-resource evidence requires an observed state change")
        if self.baseline_observed_at > self.observed_at:
            raise ValueError("Baseline must be observed before the state change")
        return self


class AttackFootprint(BaseModel):
    """Validated, run-scoped footprint *outline* for downstream correlation.

    Raw validated events are retained to preserve timestamps, test case IDs,
    observed response metrics, and recovery evidence without inventing them.
    Derived fields cannot be independently supplied or misrepresented.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    run_id: str = Field(min_length=1)
    attacker_events: list[AttackerEventInput] = Field(default_factory=list)
    environment_events: list[EnvironmentEvent] = Field(default_factory=list)
    attribution: Literal["unconfirmed"] = "unconfirmed"

    @field_validator("run_id")
    @classmethod
    def validate_run_id(cls, value: str) -> str:
        if not is_run_id(value):
            raise ValueError("A valid run ID is required (the range ID rule, as in the attacker event log)")
        return value

    @model_validator(mode="after")
    def reject_cross_run_events(self) -> AttackFootprint:
        if any(event.run_id != self.run_id for event in self.attacker_events):
            raise ValueError("An attacker event belongs to another run")
        if any(event.run_id != self.run_id for event in self.environment_events):
            raise ValueError("An environment event belongs to another run")
        return self

    @computed_field(return_type=datetime | None)
    @property
    def first_observed_at(self) -> datetime | None:
        times = [event.timestamp for event in (*self.attacker_events, *self.environment_events)]
        return min(times) if times else None

    @computed_field(return_type=datetime | None)
    @property
    def last_observed_at(self) -> datetime | None:
        times = [event.timestamp for event in (*self.attacker_events, *self.environment_events)]
        return max(times) if times else None

    @computed_field(return_type=datetime | None)
    @property
    def first_attacker_at(self) -> datetime | None:
        return min((event.timestamp for event in self.attacker_events), default=None)

    @computed_field(return_type=datetime | None)
    @property
    def last_attacker_at(self) -> datetime | None:
        return max((event.timestamp for event in self.attacker_events), default=None)

    @computed_field(return_type=list[CorrelationCandidate])
    @property
    def correlation_candidates(self) -> list[CorrelationCandidate]:
        """Eligible *environment* observations only; no pairs are inferred."""
        # No logged attacker activity means there is nothing to correlate.
        # Keep environmental context, but do not suggest a candidate link.
        if not self.attacker_events:
            return []
        candidates: list[CorrelationCandidate] = []
        for event in self.environment_events:
            if not is_correlation_candidate(event):
                continue  # identity, routine liveness, unchanged state, unknown baseline/recovery
            resource_id = event.probe if isinstance(event, TargetResponseEvent) else event.resource_id
            candidates.append(CorrelationCandidate(
                run_id=event.run_id,
                timestamp=event.timestamp,
                event_type=event.event_type,
                test_case_id=event.test_case_id,
                target_id=event.target_id,
                resource_id=resource_id,
            ))
        return candidates

    @computed_field(return_type=list[ObservedResourceChange])
    @property
    def affected_resources(self) -> list[ObservedResourceChange]:
        """Observed changed resources; impact attribution always unconfirmed."""
        changes: list[ObservedResourceChange] = []
        for event in self.environment_events:
            if not isinstance(event, ResourceObservationEvent) or event.change_detected is not True:
                continue
            # Both fields are guaranteed by the validated environment schema.
            assert event.baseline_state is not None
            assert event.baseline_observed_at is not None
            changes.append(ObservedResourceChange(
                run_id=event.run_id,
                test_case_id=event.test_case_id,
                target_id=event.target_id,
                resource_kind=event.resource_kind,
                resource_id=event.resource_id,
                baseline_state=event.baseline_state,
                observed_state=event.observed_state,
                baseline_observed_at=event.baseline_observed_at,
                observed_at=event.timestamp,
                source=event.source,
            ))
        return changes


def is_correlation_candidate(event: EnvironmentEvent) -> bool:
    """Whether an observation could show an attack's effect, and so can be paired with an action.

    Identity and unchanged or unknown states are context only. So is a probe that simply answered
    when no test case asked for it: that's the collector's routine liveness check at the start and
    end of every run. A test case's own probe counts whatever it got, and so does any probe that
    got no answer.
    """
    if isinstance(event, TargetResponseEvent):
        return event.test_case_id is not None or event.outcome != ResponseOutcome.RESPONDED
    if isinstance(event, RecoveryCheckEvent):
        return event.recovered is not None
    if isinstance(event, ResourceObservationEvent):
        return event.change_detected is True
    return False


def build_attack_footprint_outline(
    run_id: str,
    *,
    attacker_events: Iterable[AttackerEventInput | AttackerEvent | Mapping[str, Any]] = (),
    environment_events: Iterable[EnvironmentEvent | Mapping[str, Any]] = (),
) -> AttackFootprint:
    """Validate a footprint outline from saved event records for *one* run.

    ``AttackerEvent`` is the normalized dashboard API type returned by
    AttackerEventLog.read_events(); its source is known from that type.
    Raw attacker mappings MUST supply their source; unsupported actions or
    event types are rejected, not promoted to evidence. Mixed runs are rejected.
    No attempt to infer temporal pairing or attack causality is made here.
    """
    validated_attackers: list[AttackerEventInput] = []
    for event in attacker_events:
        if isinstance(event, AttackerEvent):
            payload: Mapping[str, Any] = {"source": "attacker_execution", **event.model_dump()}
        elif isinstance(event, AttackerEventInput):
            payload = event.model_dump()
        elif isinstance(event, Mapping):
            payload = event
        else:
            raise TypeError("Unsupported attacker event input")
        validated_attackers.append(AttackerEventInput.model_validate(payload))

    validated_environment: list[EnvironmentEvent] = []
    for event in environment_events:
        if isinstance(event, Mapping):
            payload = event
        elif hasattr(event, "model_dump"):
            # Revalidate model copies too; Pydantic model_copy(update=...) bypasses validation.
            payload = event.model_dump(exclude_computed_fields=True)
        else:
            raise TypeError("Unsupported environment event input")
        validated_environment.append(validate_environment_event(payload))

    return AttackFootprint(
        run_id=run_id,
        attacker_events=validated_attackers,
        environment_events=validated_environment,
    )

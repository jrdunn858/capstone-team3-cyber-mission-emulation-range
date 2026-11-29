"""Epic 4.8.2: evidence-preserving, conservative attacker/environment correlation.

Read-side analysis only. No writes to source event logs or implied causality.
Correlations require the same run, supported event types, forward timing, and
compatible test-case scope (or one unambiguous preceding attacker action).
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Iterable, Literal, Mapping, Any

import psycopg
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError, computed_field, field_validator, model_validator

from ocmer.api.schemas.runs import AttackerEvent
from ocmer.services.attack_footprint import (
    AttackFootprint,
    ObservedResourceChange,
    build_attack_footprint_outline,
)
from ocmer.services.attacker_events import AttackerEventInput
from ocmer.services.environment_event_repository import get_run_environment_events
from ocmer.services.environment_events import (
    EnvironmentEvent,
    RecoveryCheckEvent,
    ResourceObservationEvent,
    TargetResponseEvent,
)
from ocmer.services.event_log import read_events
from ocmer.services.run_keys import is_valid_run_key

# Only near-future observations can be associated with an earlier action.
# This is a configurable screening policy, NOT a claim of cause or effect.
DEFAULT_CORRELATION_WINDOW_SECONDS = 60


class CorrelatedEventPair(BaseModel):
    """A temporal/scope association that explicitly does NOT prove causation."""

    model_config = ConfigDict(extra="forbid")
    run_id: str
    attacker_event: AttackerEventInput
    environment_event: EnvironmentEvent
    time_delta_ms: float = Field(ge=0, allow_inf_nan=False)
    match_basis: Literal["matching_test_case_and_time", "unique_preceding_action_and_time"]
    attribution: Literal["unconfirmed"] = "unconfirmed"

    @model_validator(mode="after")
    def validate_pair(self) -> CorrelatedEventPair:
        if self.attacker_event.run_id != self.run_id or self.environment_event.run_id != self.run_id:
            raise ValueError("Cannot correlate events from another run")
        if self.environment_event.timestamp < self.attacker_event.timestamp:
            raise ValueError("Environment observation precedes attacker event")
        calculated = (self.environment_event.timestamp - self.attacker_event.timestamp).total_seconds() * 1000
        if abs(self.time_delta_ms - calculated) > 0.01:
            raise ValueError("Correlation time delta must be derived from original timestamps")
        if self.match_basis == "matching_test_case_and_time":
            if not self.attacker_event.test_case_id or self.attacker_event.test_case_id != self.environment_event.test_case_id:
                raise ValueError("Matched test case IDs are required")
        elif self.environment_event.test_case_id is not None:
            raise ValueError("An unscoped match cannot claim an explicitly scoped event")
        return self


class CorrelatedAttackFootprint(BaseModel):
    """Only correlated pairs are in `correlations`; other events aren't linked.

    Original source models are embedded in each pair to preserve provenance,
    timestamps, observed metrics, and exact event type. Affected resources
    are observed changes linked to these pairs, not proven attack damage.
    """

    model_config = ConfigDict(extra="forbid")
    run_id: str
    correlations: list[CorrelatedEventPair] = Field(default_factory=list)
    affected_resources: list[ObservedResourceChange] = Field(default_factory=list)
    attacker_event_count: int = Field(ge=0)
    environment_event_count: int = Field(ge=0)
    unmatched_attacker_count: int = Field(ge=0)
    unmatched_environment_count: int = Field(ge=0)
    correlation_window_seconds: int = Field(ge=1)
    attribution: Literal["unconfirmed"] = "unconfirmed"

    @field_validator("run_id")
    @classmethod
    def valid_run(cls, value: str) -> str:
        if not is_valid_run_key(value) or len(value) <= len("run-"):
            raise ValueError("A valid run ID is required")
        return value

    @model_validator(mode="after")
    def no_cross_run_links(self) -> CorrelatedAttackFootprint:
        if any(link.run_id != self.run_id for link in self.correlations):
            raise ValueError("Correlated pairs must belong to the requested run")
        if any(item.run_id != self.run_id for item in self.affected_resources):
            raise ValueError("Affected resources must belong to the requested run")
        return self

    @computed_field(return_type=datetime | None)
    @property
    def first_correlated_at(self) -> datetime | None:
        return min((link.attacker_event.timestamp for link in self.correlations), default=None)

    @computed_field(return_type=datetime | None)
    @property
    def last_correlated_at(self) -> datetime | None:
        return max((link.environment_event.timestamp for link in self.correlations), default=None)


def _eligible_environment_event(event: EnvironmentEvent) -> bool:
    """Use 4.8.1's explicitly supported candidates, never identity or no-change."""
    return (
        isinstance(event, TargetResponseEvent)
        or isinstance(event, RecoveryCheckEvent) and event.recovered is not None
        or isinstance(event, ResourceObservationEvent) and event.change_detected is True
    )


def _target_in_run(event: EnvironmentEvent, run_id: str) -> bool:
    """Exclude a foreign OCMER target even if the event's run_id was forged.

    Generic external resource IDs aren't assumed to belong to OCMER and aren't
    rewritten. Docker-created run targets have an unambiguous run prefix.
    """
    scoped_prefix = f"ocmer-{run_id}-"
    values: list[str | None] = [event.target_id]
    if isinstance(event, ResourceObservationEvent) and event.resource_kind in ("container", "network"):
        values.append(event.resource_id)
    for value in values:
        if value and value.startswith("ocmer-run-") and not value.startswith(scoped_prefix):
            return False
    return True


def correlate_attack_footprint(
    run_id: str,
    *,
    attacker_events: Iterable[AttackerEventInput | AttackerEvent | Mapping[str, Any]] = (),
    environment_events: Iterable[EnvironmentEvent | Mapping[str, Any]] = (),
    window_seconds: int = DEFAULT_CORRELATION_WINDOW_SECONDS,
) -> CorrelatedAttackFootprint:
    """Correlate validated events into one run-scoped candidate footprint.

    Matching policy:
    * Environment event must be a 4.8.1 impact *candidate*.
    * Environment timestamp must be >= action and <= action + window.
    * If environment has a test_case_id, require an exact attacker match.
    * Otherwise accept only ONE preceding action within the window; this is
      deliberately labeled a weaker temporal-only association.
    * If several same-test-case actions qualify, choose the nearest preceding;
      equal latest timestamps are ambiguous and remain uncorrelated.
    * Correlation is NEVER proof of attack success or causality.

    Unsupported/mixed-run inputs are rejected by the 4.8.1 contract. File-based
    readers instead filter corrupt/foreign lines before they reach this helper.
    """
    if isinstance(window_seconds, bool) or not isinstance(window_seconds, int) or window_seconds < 1:
        raise ValueError("window_seconds must be a positive integer")

    outline: AttackFootprint = build_attack_footprint_outline(
        run_id,
        attacker_events=attacker_events,
        environment_events=environment_events,
    )
    window = timedelta(seconds=window_seconds)
    links: list[CorrelatedEventPair] = []
    matched_attacker_indices: set[int] = set()
    matched_environment_indices: set[int] = set()
    matched_resource_changes: set[tuple[str, datetime, str]] = set()
    affected: list[ObservedResourceChange] = []
    # Capture validated resources already derived by the 4.8.1 contract.
    resource_map = {
        (r.resource_id, r.observed_at, r.target_id or ""): r for r in outline.affected_resources
    }

    for env_index, environment in enumerate(outline.environment_events):
        if not _eligible_environment_event(environment) or not _target_in_run(environment, outline.run_id):
            continue

        possible = [
            (index, attacker)
            for index, attacker in enumerate(outline.attacker_events)
            if timedelta(0) <= environment.timestamp - attacker.timestamp <= window
            and (environment.test_case_id is None or attacker.test_case_id == environment.test_case_id)
        ]
        if not possible:
            continue

        if environment.test_case_id is None:
            # Without test case or structured attack target, don't invent a tie.
            if len(possible) != 1:
                continue
            attack_index, attacker = possible[0]
            basis: Literal["matching_test_case_and_time", "unique_preceding_action_and_time"] = "unique_preceding_action_and_time"
        else:
            latest_at = max(candidate.timestamp for _, candidate in possible)
            nearest = [(i, a) for i, a in possible if a.timestamp == latest_at]
            if len(nearest) != 1:
                continue
            attack_index, attacker = nearest[0]
            basis = "matching_test_case_and_time"

        link = CorrelatedEventPair(
            run_id=outline.run_id,
            attacker_event=attacker,
            environment_event=environment,
            time_delta_ms=(environment.timestamp - attacker.timestamp).total_seconds() * 1000,
            match_basis=basis,
        )
        links.append(link)
        matched_attacker_indices.add(attack_index)
        matched_environment_indices.add(env_index)

        if isinstance(environment, ResourceObservationEvent) and environment.change_detected is True:
            key = (environment.resource_id, environment.timestamp, environment.target_id or "")
            if key in resource_map and key not in matched_resource_changes:
                affected.append(resource_map[key])
                matched_resource_changes.add(key)

    links.sort(key=lambda pair: (pair.environment_event.timestamp, pair.attacker_event.timestamp))
    return CorrelatedAttackFootprint(
        run_id=outline.run_id,
        correlations=links,
        affected_resources=affected,
        attacker_event_count=len(outline.attacker_events),
        environment_event_count=len(outline.environment_events),
        unmatched_attacker_count=len(outline.attacker_events) - len(matched_attacker_indices),
        unmatched_environment_count=len(outline.environment_events) - len(matched_environment_indices),
        correlation_window_seconds=window_seconds,
    )


def get_run_attack_footprint(
    conn: psycopg.Connection,
    run_id: str,
    *,
    window_seconds: int = DEFAULT_CORRELATION_WINDOW_SECONDS,
) -> CorrelatedAttackFootprint:
    """Build footprint from real run's existing persisted logs (no new writes).

    DB check is performed by get_run_environment_events, which raises RunNotFound
    for an unknown run even when orphaned attacker/environment log files exist.
    Both JSONL readers reject lines embedded with another run ID. The API's
    older AttackerEvent schema permits arbitrary `action`, so only supported
    actions are admitted to the 4.8.1 validator; unsupported actions are ignored.
    """
    environment = get_run_environment_events(conn, run_id)
    validated_attackers: list[AttackerEventInput] = []
    for event in read_events(run_id):
        try:
            validated_attackers.append(AttackerEventInput.model_validate({
                "source": "attacker_execution", **event.model_dump()
            }))
        except (ValidationError, ValueError):
            # This does not turn an unknown action into confirmed attack evidence.
            continue
    return correlate_attack_footprint(
        run_id,
        attacker_events=validated_attackers,
        environment_events=environment,
        window_seconds=window_seconds,
    )

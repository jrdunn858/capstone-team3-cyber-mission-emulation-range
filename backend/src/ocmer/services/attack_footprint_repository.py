"""Epic 4.8.3: store an evidence-labeled attack-footprint snapshot per completed run.

Reuse 4.8.2 correlations; do not change attacker/environment source logs.
An ended run may have no executed tests or attacker evidence. In that situation
we still save a *partial* artifact and explicitly disclose missing telemetry.

Files are written atomically to data/runs/<run_id>/attack_footprint.json. The
run and test case identities come from PostgreSQL, never from supplied input.
"""

from __future__ import annotations

import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

import psycopg
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from ocmer.api.schemas.runs import CleanupStatus, RunDetail, RunStatus, TestCaseOutcome
from ocmer.db.run_queries import get_run_detail
from ocmer.db.runs import RunNotFound
from ocmer.services.attack_footprint_correlation import (
    CorrelatedAttackFootprint,
    CorrelatedEventPair,
    get_run_attack_footprint,
)
from ocmer.services.event_log import event_log_path

FOOTPRINT_FILE_NAME = "attack_footprint.json"
TERMINAL_STATUSES = frozenset({"passed", "failed", "killed", "error"})
COMPLETED_TEST_RESULTS = frozenset({"pass", "fail"})


class RunNotFinished(ValueError):
    """A footprint can't be finalized for a run still in progress."""


class StoredFootprintNotFound(FileNotFoundError):
    """No saved snapshot exists for this real run yet."""


class InvalidStoredFootprint(ValueError):
    """The on-disk snapshot is malformed or does not match its owning run."""


class TestCaseFootprint(BaseModel):
    """Only explicitly test-case-scoped pairs may be associated with this case."""

    model_config = ConfigDict(extra="forbid")
    run_id: str
    test_case_id: str
    test_result: TestCaseOutcome
    correlations: list[CorrelatedEventPair] = Field(default_factory=list)
    attacker_event_count: int = Field(ge=0)
    environment_event_count: int = Field(ge=0)
    evidence_status: Literal["complete", "incomplete"]
    missing_evidence: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def test_case_association(self) -> TestCaseFootprint:
        for pair in self.correlations:
            if (pair.run_id != self.run_id
                    or pair.attacker_event.test_case_id != self.test_case_id
                    or pair.environment_event.test_case_id != self.test_case_id):
                raise ValueError("Test case footprint contains a pair from a different run or test case")
        if self.evidence_status == "complete" and (
            self.missing_evidence or self.test_result.value not in COMPLETED_TEST_RESULTS
            or self.attacker_event_count == 0 or self.environment_event_count == 0
            or not self.correlations
        ):
            raise ValueError("Incomplete test case telemetry cannot be labeled complete")
        return self


class StoredAttackFootprint(BaseModel):
    """On-disk snapshot with explicit evidence completeness, never causal proof."""

    model_config = ConfigDict(extra="forbid")
    schema_version: Literal[1] = 1
    run_id: str
    generated_at: AwareDatetime
    run_status: RunStatus
    run_ended_at: AwareDatetime | None = None
    cleanup_status: CleanupStatus | None = None
    telemetry_status: Literal["complete", "incomplete"]
    missing_evidence: list[str] = Field(default_factory=list)
    test_cases: list[TestCaseFootprint] = Field(default_factory=list)
    footprint: CorrelatedAttackFootprint

    @model_validator(mode="after")
    def validate_snapshot(self) -> StoredAttackFootprint:
        if self.footprint.run_id != self.run_id:
            raise ValueError("Footprint belongs to a different run")
        ids = [tc.test_case_id for tc in self.test_cases]
        if len(ids) != len(set(ids)):
            raise ValueError("Duplicate test cases in stored footprint")
        if any(tc.run_id != self.run_id for tc in self.test_cases):
            raise ValueError("Test case belongs to a different run")
        if self.telemetry_status == "complete":
            if (self.missing_evidence or self.run_status.value not in {"passed", "failed"}
                    or self.run_ended_at is None or self.cleanup_status is None
                    or not self.test_cases or any(tc.evidence_status != "complete" for tc in self.test_cases)
                    or not self.footprint.correlations
                    or self.footprint.attacker_event_count == 0
                    or self.footprint.environment_event_count == 0):
                raise ValueError("Incomplete telemetry cannot be presented as a complete footprint")
        return self


def _path(run_id: str, data_dir: Path | None = None) -> Path:
    # Reuse the attacker's strict ID validator, not the more permissive prefix-only check.
    # Always validate even for reads: path traversal must not select another run's files.
    validated_path = event_log_path(run_id)
    return (Path(data_dir) / "runs" / run_id / FOOTPRINT_FILE_NAME
            if data_dir is not None else validated_path.with_name(FOOTPRINT_FILE_NAME))


def _require_run(conn: psycopg.Connection, run_id: str) -> RunDetail:
    try:
        _path(run_id)
    except ValueError as error:
        raise RunNotFound(f"Invalid run ID {run_id!r}") from error
    run = get_run_detail(conn, run_id)
    if run is None:
        raise RunNotFound(f"Run {run_id} not found")
    return run


def _build_snapshot(run: RunDetail, footprint: CorrelatedAttackFootprint) -> StoredAttackFootprint:
    valid_ids = {tc.test_case_id for tc in run.test_cases}
    missing: list[str] = []
    if run.status.value not in {"passed", "failed"}:
        missing.append("run_did_not_complete_normally")
    if run.ended_at is None:
        missing.append("run_missing_end_timestamp")
    if run.cleanup_status is None:
        missing.append("run_cleanup_not_recorded")
    if not run.test_cases:
        missing.append("no_test_cases")
    if footprint.attacker_event_count == 0:
        missing.append("no_attacker_events")
    if footprint.environment_event_count == 0:
        missing.append("no_environment_events")
    if not footprint.correlations:
        missing.append("no_correlated_events")

    # The 4.8.2 read-side model checks run IDs, but an event's test_case_id
    # may still name a nonexistent case. Never present that link as belonging
    # to the run's real test plan.
    unknown_case_links = [
        pair for pair in footprint.correlations
        if (pair.attacker_event.test_case_id is not None
            and pair.attacker_event.test_case_id not in valid_ids)
        or (pair.environment_event.test_case_id is not None
            and pair.environment_event.test_case_id not in valid_ids)
    ]
    if unknown_case_links:
        missing.append("unrecognized_test_case_evidence")
        # Never retain a foreign/unknown test-case association in the saved
        # correlated pairs, even when the run ID itself matches. Counters
        # continue to represent all validated source records, but unmatched
        # counts increase to reflect evidence excluded from the saved links.
        allowed = [pair for pair in footprint.correlations if pair not in unknown_case_links]
        def attack_fingerprint(pair: CorrelatedEventPair) -> str:
            return pair.attacker_event.model_dump_json()
        def environment_fingerprint(pair: CorrelatedEventPair) -> str:
            return pair.environment_event.model_dump_json(exclude_computed_fields=True)
        removed_attackers = {attack_fingerprint(pair) for pair in unknown_case_links} - {
            attack_fingerprint(pair) for pair in allowed
        }
        removed_environments = {environment_fingerprint(pair) for pair in unknown_case_links} - {
            environment_fingerprint(pair) for pair in allowed
        }
        accepted_resource_keys = {
            (pair.environment_event.resource_id, pair.environment_event.timestamp, pair.environment_event.target_id)
            for pair in allowed if getattr(pair.environment_event, "resource_id", None) is not None
        }
        original = footprint.model_dump(exclude_computed_fields=True)
        original["correlations"] = [pair.model_dump(exclude_computed_fields=True) for pair in allowed]
        original["affected_resources"] = [
            resource.model_dump() for resource in footprint.affected_resources
            if (resource.resource_id, resource.observed_at, resource.target_id) in accepted_resource_keys
        ]
        original["unmatched_attacker_count"] = min(
            footprint.attacker_event_count,
            footprint.unmatched_attacker_count + len(removed_attackers),
        )
        original["unmatched_environment_count"] = min(
            footprint.environment_event_count,
            footprint.unmatched_environment_count + len(removed_environments),
        )
        footprint = CorrelatedAttackFootprint.model_validate(original)

    cases: list[TestCaseFootprint] = []
    for case in run.test_cases:
        case_id = case.test_case_id
        # A temporal-only event with no explicit test-case ID stays at run
        # level; it is not silently assigned to this test case.
        scoped = [
            pair for pair in footprint.correlations
            if pair.attacker_event.test_case_id == case_id
            and pair.environment_event.test_case_id == case_id
        ]
        attacker_count = len({
            (pair.attacker_event.timestamp, pair.attacker_event.action, pair.attacker_event.detail)
            for pair in scoped
        })
        environment_count = len(scoped)
        reasons: list[str] = []
        if case.result.value not in COMPLETED_TEST_RESULTS:
            reasons.append("test_case_not_executed_or_incomplete")
        if not scoped:
            reasons.append("no_test_case_scoped_correlation")
        if attacker_count == 0:
            reasons.append("no_test_case_attacker_evidence")
        if environment_count == 0:
            reasons.append("no_test_case_environment_evidence")
        if reasons:
            missing.append(f"test_case_incomplete:{case_id}")
        cases.append(TestCaseFootprint(
            run_id=run.run_id,
            test_case_id=case_id,
            test_result=case.result,
            correlations=scoped,
            attacker_event_count=attacker_count,
            environment_event_count=environment_count,
            evidence_status="incomplete" if reasons else "complete",
            missing_evidence=reasons,
        ))

    return StoredAttackFootprint(
        run_id=run.run_id,
        generated_at=datetime.now(timezone.utc),
        run_status=run.status,
        run_ended_at=run.ended_at,
        cleanup_status=run.cleanup_status,
        telemetry_status="incomplete" if missing else "complete",
        missing_evidence=missing,
        test_cases=cases,
        footprint=footprint,
    )


def generate_and_store_attack_footprint(
    conn: psycopg.Connection,
    run_id: str,
    *,
    data_dir: Path | None = None,
) -> StoredAttackFootprint:
    """Generate from persisted events for one terminal PostgreSQL run.

    Calling twice refreshes the same run's snapshot; no source telemetry is
    changed. This is also used by the pipeline after final cleanup is recorded.
    """
    run = _require_run(conn, run_id)
    if run.status.value not in TERMINAL_STATUSES:
        raise RunNotFinished(f"Run {run_id} has not finished (status={run.status.value})")
    footprint = get_run_attack_footprint(conn, run_id)
    snapshot = _build_snapshot(run, footprint)
    target = _path(run_id, data_dir)
    target.parent.mkdir(parents=True, exist_ok=True)
    temp_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=target.parent,
            prefix=".attack_footprint-", suffix=".tmp", delete=False,
        ) as stream:
            temp_name = stream.name
            stream.write(snapshot.model_dump_json(indent=2, exclude_computed_fields=True))
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_name, target)
    finally:
        if temp_name and os.path.exists(temp_name):
            os.unlink(temp_name)
    return snapshot


def get_stored_attack_footprint(
    conn: psycopg.Connection,
    run_id: str,
    *,
    data_dir: Path | None = None,
) -> StoredAttackFootprint:
    """Require real run ownership and reject missing, corrupt or cross-run snapshots."""
    _require_run(conn, run_id)
    target = _path(run_id, data_dir)
    try:
        payload = target.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise StoredFootprintNotFound(f"No attack footprint is saved for run {run_id} yet") from None
    try:
        snapshot = StoredAttackFootprint.model_validate_json(payload)
        if snapshot.run_id != run_id:
            raise ValueError("Stored footprint is associated with a different run")
    except (ValueError, TypeError) as error:
        raise InvalidStoredFootprint(f"Invalid stored footprint for run {run_id}: {error}") from error
    return snapshot

"""Epic 4.6.2: forward SAVED run telemetry into optional OpenSearch storage.

Source of truth: GET /api/runs/{run_id} reads PostgreSQL, and
GET /api/runs/{run_id}/events reads the run's JSONL log. Nothing here
updates/deletes either source. Useful for seeded data and for backfilling
real executions after the Testing Center begins generating them.

A RunDetail has no per-test completion timestamp. For evaluations we use
its end time (or start time for an active run) as RUN-level context; this
must not be interpreted as the test's actual completion time.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from collections import Counter
from dataclasses import dataclass
from typing import Any

import httpx
from pydantic import ValidationError

from ocmer.api.schemas.runs import AttackerEvent, RunDetail, TestCaseOutcome
from ocmer.services.attacker_events import AttackerEventInput
from ocmer.services.event_log import is_run_id
from ocmer.services.opensearch_telemetry import EvaluationTelemetry, OpenSearchTelemetryStore

LOGGER = logging.getLogger(__name__)
_COMPLETED = {TestCaseOutcome.PASS, TestCaseOutcome.FAIL, TestCaseOutcome.ERROR}


class TelemetrySourceError(RuntimeError):
    """Unable to obtain a consistent run and its events from the MVP APIs."""


@dataclass(frozen=True)
class ForwardReport:
    run_id: str
    evaluations_indexed: int = 0
    attacker_events_indexed: int = 0
    invalid_skipped: int = 0
    not_completed_skipped: int = 0
    ingestion_failed: int = 0

    @property
    def success(self) -> bool:
        return self.invalid_skipped == 0 and self.ingestion_failed == 0


class RunTelemetryForwarder:
    """Read persisted telemetry through existing APIs and publish valid copies.

    Clients are injectable so tests can prove the source remains unmodified.
    """

    def __init__(
        self,
        store: OpenSearchTelemetryStore,
        *,
        api_base_url: str = "http://127.0.0.1:8000",
        client: httpx.Client | None = None,
        timeout_seconds: float = 5.0,
    ) -> None:
        if not api_base_url.startswith(("http://", "https://")):
            raise ValueError("API base URL must use HTTP or HTTPS")
        self.store = store
        self.api_base_url = api_base_url.rstrip("/")
        self._owns_client = client is None
        self.client = client if client is not None else httpx.Client(timeout=timeout_seconds)

    def close(self) -> None:
        if self._owns_client:
            self.client.close()

    def __enter__(self) -> "RunTelemetryForwarder":
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()

    def _read_json(self, path: str) -> Any:
        try:
            response = self.client.get(f"{self.api_base_url}{path}")
            response.raise_for_status()
            return response.json()
        except (httpx.RequestError, httpx.HTTPStatusError, ValueError) as exc:
            raise TelemetrySourceError(f"Could not read {path} ({type(exc).__name__})") from exc

    @staticmethod
    def _id(kind: str, *parts: str) -> str:
        # Hex IDs are path-safe and give a stable index key for retries.
        digest = hashlib.sha256("\x00".join(parts).encode("utf-8")).hexdigest()
        return f"{kind}-{digest}"

    def forward_run(self, run_id: str) -> ForwardReport:
        if not is_run_id(run_id):
            raise ValueError("Invalid run ID")

        # Fetch both BEFORE publishing anything, so a missing/unavailable API
        # cannot cause a misleading partial export. We never change the sources.
        raw_run = self._read_json(f"/api/runs/{run_id}")
        raw_events = self._read_json(f"/api/runs/{run_id}/events")
        try:
            run = RunDetail.model_validate(raw_run)
        except ValidationError as exc:
            raise TelemetrySourceError("Run API returned invalid run details") from exc
        if run.run_id != run_id:
            raise TelemetrySourceError("Run API returned a different run ID")
        if not isinstance(raw_events, list):
            raise TelemetrySourceError("Events API did not return a list")

        evaluations_indexed = attacker_events_indexed = 0
        invalid_skipped = not_completed_skipped = ingestion_failed = 0
        # Asked once: if OpenSearch is down, every document counts as failed straight away,
        # instead of each one waiting for the connection to time out.
        available = self.store.ensure_index()
        run_timestamp = run.ended_at or run.started_at
        valid_test_ids = {case.test_case_id for case in run.test_cases}

        for test in run.test_cases:
            if test.result not in _COMPLETED:
                # A pending/not_run test has no evaluation to forward.
                not_completed_skipped += 1
                continue
            try:
                payload = EvaluationTelemetry.model_validate({
                    "run_id": run_id,
                    "test_case_id": test.test_case_id,
                    "timestamp": run_timestamp,
                    "result": test.result,
                    "expected_outcome": test.expected_outcome,
                    "actual_outcome": test.actual_outcome,
                })
            except ValidationError:
                invalid_skipped += 1
                LOGGER.warning("Skipped invalid evaluation: run=%s test=%s", run_id, test.test_case_id)
                continue
            doc_id = self._id("evaluation", run_id, test.test_case_id)
            if available and self.store.publish_evaluation(payload, document_id=doc_id):
                evaluations_indexed += 1
            else:
                ingestion_failed += 1

        # Identical events may legitimately appear twice: give them distinct
        # but stable ordinal IDs so replay doesn't multiply stored documents.
        seen_events: Counter[str] = Counter()
        for number, raw in enumerate(raw_events, start=1):
            try:
                # Reject unrecognized fields rather than silently discarding them.
                allowed = {"run_id", "test_case_id", "timestamp", "action", "detail"}
                if not isinstance(raw, dict) or set(raw) - allowed:
                    raise ValueError("attacker event has unexpected fields")
                event = AttackerEvent.model_validate(raw)
                if event.run_id != run_id:
                    raise ValueError("event belongs to another run")
                if event.test_case_id is not None and event.test_case_id not in valid_test_ids:
                    raise ValueError("event has unknown test-case ID")
                payload = AttackerEventInput.model_validate({
                    "source": "attacker_execution",
                    **event.model_dump(),
                })
            except (ValidationError, ValueError, TypeError):
                invalid_skipped += 1
                LOGGER.warning("Skipped invalid attacker event: run=%s item=%s", run_id, number)
                continue
            serialized = json.dumps(payload.model_dump(mode="json", exclude_none=True), sort_keys=True)
            seen_events[serialized] += 1
            doc_id = self._id("attacker", run_id, serialized, str(seen_events[serialized]))
            if available and self.store.publish_attacker(payload, document_id=doc_id):
                attacker_events_indexed += 1
            else:
                ingestion_failed += 1

        return ForwardReport(
            run_id=run_id,
            evaluations_indexed=evaluations_indexed,
            attacker_events_indexed=attacker_events_indexed,
            invalid_skipped=invalid_skipped,
            not_completed_skipped=not_completed_skipped,
            ingestion_failed=ingestion_failed,
        )

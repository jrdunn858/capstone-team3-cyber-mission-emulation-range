"""Epic 4.6.1: optional OpenSearch storage for evaluation and attacker telemetry.

OpenSearch is a secondary, best-effort destination, not the source of truth.
Writes never require PostgreSQL or change the existing JSONL event log.
Live Testing Center publishing is planned separately under 4.6.2.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime
from typing import Any, Literal, Mapping

import httpx
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from ocmer.services.attacker_events import AttackerEventInput

LOGGER = logging.getLogger(__name__)

INDEX_NAME = "ocmer-telemetry-v1"

# Explicit field types preserve exact run/test IDs and make timestamps searchable.
# No arbitrary fields are accepted by the index or by the evaluation model.
INDEX_DEFINITION: dict[str, Any] = {
    "settings": {"number_of_shards": 1, "number_of_replicas": 0},
    "mappings": {
        "dynamic": "strict",
        "properties": {
            "kind": {"type": "keyword"},
            "source": {"type": "keyword"},
            "run_id": {"type": "keyword"},
            "test_case_id": {"type": "keyword"},
            "timestamp": {"type": "date"},
            "action": {"type": "keyword"},
            "detail": {"type": "text"},
            "result": {"type": "keyword"},
            "expected_outcome": {"type": "text"},
            "actual_outcome": {"type": "text"},
        },
    },
}


class EvaluationTelemetry(BaseModel):
    """Validated test-case evaluation event, referencing a specific run."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    kind: Literal["evaluation"] = "evaluation"
    run_id: str = Field(min_length=1, pattern=r"^[a-z0-9][a-z0-9_-]*$")
    test_case_id: str = Field(min_length=1)
    timestamp: AwareDatetime
    result: Literal["pass", "fail", "error", "not_run"]
    expected_outcome: str = Field(min_length=1)
    actual_outcome: str | None = None


class OpenSearchTelemetryStore:
    """Validates incoming telemetry and stores it in an optional OpenSearch index.

    Invalid payloads raise Pydantic ValidationError before any network request.
    Network outages, timeouts, and OpenSearch rejection return False without
    propagating errors into the evaluation workflow.

    Pass an httpx.Client for injection in tests, or let the store own its client.
    """

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:9200",
        *,
        index_name: str = INDEX_NAME,
        client: httpx.Client | None = None,
        timeout_seconds: float = 2.0,
    ) -> None:
        if not base_url.startswith(("http://", "https://")):
            raise ValueError("OpenSearch URL must start with http:// or https://")
        if not index_name or not index_name.replace("-", "").replace("_", "").isalnum():
            raise ValueError("Invalid OpenSearch index name")
        self.base_url = base_url.rstrip("/")
        self.index_name = index_name
        self._owned_client = client is None
        self.client = client or httpx.Client(timeout=timeout_seconds)
        self._index_ready = False

    def close(self) -> None:
        if self._owned_client:
            self.client.close()

    def __enter__(self) -> "OpenSearchTelemetryStore":
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()

    def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response | None:
        try:
            response = self.client.request(
                method,
                f"{self.base_url}/{self.index_name}{path}",
                **kwargs,
            )
        except httpx.RequestError as error:
            LOGGER.warning("OpenSearch telemetry unavailable (%s)", type(error).__name__)
            return None
        return response

    def ensure_index(self) -> bool:
        """Configure a strict mapping; safe to repeat if this index already exists."""
        if self._index_ready:
            return True
        response = self._request("PUT", "", json=INDEX_DEFINITION)
        if response is None:
            return False
        if response.status_code in (200, 201):
            self._index_ready = True
            return True
        if response.status_code == 400:
            try:
                already_exists = response.json().get("error", {}).get("type") == "resource_already_exists_exception"
            except (ValueError, AttributeError):
                already_exists = False
            if already_exists:
                self._index_ready = True
                return True
        LOGGER.warning("Could not configure telemetry index (HTTP %d)", response.status_code)
        return False

    @staticmethod
    def _check_document_id(document_id: str) -> None:
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", document_id):
            raise ValueError("Invalid OpenSearch document ID")

    def refresh(self) -> bool:
        """Make every document written so far searchable now, instead of within a second."""
        response = self._request("POST", "/_refresh")
        return response is not None and response.status_code == 200

    def delete_document(self, document_id: str) -> bool:
        """Remove one document, as the smoke check does with its samples. True if it was removed."""
        self._check_document_id(document_id)
        response = self._request("DELETE", f"/_doc/{document_id}")
        return response is not None and response.status_code == 200

    def _send(self, document: dict[str, Any], *, document_id: str | None = None) -> bool:
        """Write a document. A stable ID makes forwarding/retries idempotent."""
        if document_id is not None:
            self._check_document_id(document_id)
        if not self.ensure_index():
            return False
        # The normal 4.6.1 API still uses POST; 4.6.2 supplies stable IDs.
        method = "PUT" if document_id is not None else "POST"
        path = f"/_doc/{document_id}" if document_id is not None else "/_doc"
        response = self._request(method, path, json=document)
        if response is None:
            return False
        if response.status_code in (200, 201):
            return True
        LOGGER.warning("OpenSearch rejected telemetry document (HTTP %d)", response.status_code)
        return False

    def publish_evaluation(
        self, payload: EvaluationTelemetry | Mapping[str, Any], *, document_id: str | None = None
    ) -> bool:
        """Validate and publish one test evaluation. False means not indexed."""
        validated = EvaluationTelemetry.model_validate(payload)
        return self._send(validated.model_dump(mode="json", exclude_none=True), document_id=document_id)

    def publish_attacker(
        self, payload: AttackerEventInput | Mapping[str, Any], *, document_id: str | None = None
    ) -> bool:
        """Reuse Epic 4.4 validation; preserve source, IDs, action and time."""
        validated = AttackerEventInput.model_validate(payload)
        document = {
            "kind": "attacker",
            **validated.model_dump(mode="json", exclude_none=True),
        }
        return self._send(document, document_id=document_id)

"""Epic 4.6.3: exact, read-only searches of centralized run telemetry.

OpenSearch is secondary storage. This module never changes PostgreSQL,
JSONL event logs, or the OpenSearch index. Search errors are NOT treated as
an empty result set. Query IDs match the existing keyword index mapping.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Literal

import httpx
from pydantic import ValidationError

from ocmer.services.attacker_events import AttackerEventInput
from ocmer.services.opensearch_telemetry import (
    EvaluationTelemetry,
    OpenSearchTelemetryStore,
)

TelemetryKind = Literal["evaluation", "attacker"]
_RUN_ID = re.compile(r"run-[A-Za-z0-9][A-Za-z0-9_-]*\Z")
_TEST_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}\Z")


class TelemetrySearchError(RuntimeError):
    """OpenSearch is unavailable or returned an invalid/inconsistent response."""


@dataclass(frozen=True)
class TelemetrySearchResult:
    total: int
    records: tuple[dict[str, Any], ...]
    index_exists: bool = True


class OpenSearchTelemetrySearcher:
    """Search telemetry by run ID, test ID, or their intersection.

    Run and test IDs are stored as keyword fields, so use `term` filters.
    An unknown ID yields no matches; a connection failure raises an error.
    """

    def __init__(self, store: OpenSearchTelemetryStore) -> None:
        self.store = store

    def search(
        self,
        *,
        run_id: str | None = None,
        test_case_id: str | None = None,
        kind: TelemetryKind | None = None,
        limit: int = 50,
    ) -> TelemetrySearchResult:
        if run_id is None and test_case_id is None:
            raise ValueError("Provide --run-id and/or --test-case-id")
        if run_id is not None and (
            not isinstance(run_id, str) or _RUN_ID.fullmatch(run_id) is None
        ):
            raise ValueError("Invalid run ID")
        if test_case_id is not None and (
            not isinstance(test_case_id, str) or _TEST_ID.fullmatch(test_case_id) is None
        ):
            raise ValueError("Invalid test-case ID")
        if kind is not None and kind not in ("evaluation", "attacker"):
            raise ValueError("Invalid telemetry kind")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
            raise ValueError("Limit must be between 1 and 100")

        filters: list[dict[str, Any]] = []
        if run_id is not None:
            filters.append({"term": {"run_id": run_id}})
        if test_case_id is not None:
            filters.append({"term": {"test_case_id": test_case_id}})
        if kind is not None:
            filters.append({"term": {"kind": kind}})

        body = {
            "size": limit,
            "track_total_hits": True,
            "query": {"bool": {"filter": filters}},
            "sort": [{"timestamp": {"order": "asc"}}],
        }
        try:
            response = self.store.client.request(
                "POST",
                f"{self.store.base_url}/{self.store.index_name}/_search",
                json=body,
            )
        except httpx.RequestError as exc:
            raise TelemetrySearchError(
                f"OpenSearch unavailable ({type(exc).__name__})"
            ) from exc

        if response.status_code == 404:
            try:
                error_type = response.json().get("error", {}).get("type")
            except (ValueError, AttributeError):
                error_type = None
            if error_type == "index_not_found_exception":
                return TelemetrySearchResult(total=0, records=(), index_exists=False)

        if response.status_code != 200:
            raise TelemetrySearchError(f"OpenSearch search failed (HTTP {response.status_code})")

        try:
            data = response.json()
            if not isinstance(data, dict):
                raise ValueError("Expected an object")
            if data.get("timed_out") is True:
                raise ValueError("Search timed out")
            shards = data.get("_shards", {})
            if not isinstance(shards, dict) or shards.get("failed", 0) != 0:
                raise ValueError("Some search shards failed")
            hits_obj = data["hits"]
            total = hits_obj["total"]
            if isinstance(total, dict):
                if total.get("relation") != "eq":
                    raise ValueError("Inexact hit count")
                total = total["value"]
            hits = hits_obj["hits"]
            if type(total) is not int or total < 0 or not isinstance(hits, list):
                raise ValueError("Invalid search hit count or hits")
            if len(hits) > limit or len(hits) > total:
                raise ValueError("Inconsistent search hit count")
            if total > 0 and not hits:
                raise ValueError("OpenSearch reported matches without documents")
            records = []
            for hit in hits:
                source = hit["_source"]
                if not isinstance(source, dict):
                    raise ValueError("Search hit is not an object")
                doc_kind = source.get("kind")
                if doc_kind == "evaluation":
                    doc = EvaluationTelemetry.model_validate(source).model_dump(
                        mode="json", exclude_none=True
                    )
                elif doc_kind == "attacker":
                    doc = {"kind": "attacker", **AttackerEventInput.model_validate(
                        {key: val for key, val in source.items() if key != "kind"}
                    ).model_dump(mode="json", exclude_none=True)}
                else:
                    raise ValueError("Unknown telemetry kind")
                if run_id is not None and doc["run_id"] != run_id:
                    raise ValueError("Search returned another run's data")
                if test_case_id is not None and doc.get("test_case_id") != test_case_id:
                    raise ValueError("Search returned another test case's data")
                if kind is not None and doc_kind != kind:
                    raise ValueError("Search returned the wrong telemetry kind")
                records.append(doc)
            return TelemetrySearchResult(total=total, records=tuple(records))
        except (ValueError, KeyError, TypeError, ValidationError) as exc:
            raise TelemetrySearchError("OpenSearch returned invalid or unrelated telemetry") from exc

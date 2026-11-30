"""Acceptance tests for Epic 4.6.3: exact ID searches and safe empty results."""

from __future__ import annotations


import json
import sys
from copy import deepcopy
from pathlib import Path

import httpx
import pytest

# Make the backend/scripts directory importable during pytest execution.
BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))


from ocmer.services.opensearch_search import (
    OpenSearchTelemetrySearcher,
    TelemetrySearchError,
)
from ocmer.services.opensearch_telemetry import OpenSearchTelemetryStore


DOCS = [
    {
        "kind": "evaluation",
        "run_id": "run-demo-0002",
        "test_case_id": "tc-01",
        "timestamp": "2026-11-25T20:00:00Z",
        "result": "pass",
        "expected_outcome": "ok",
        "actual_outcome": "ok",
    },
    {
        "kind": "evaluation",
        "run_id": "run-demo-0002",
        "test_case_id": "tc-02",
        "timestamp": "2026-11-25T20:00:01Z",
        "result": "fail",
        "expected_outcome": "connection accepted",
        "actual_outcome": "connection refused",
    },
    {
        "kind": "attacker",
        "source": "attacker_execution",
        "run_id": "run-demo-0002",
        "test_case_id": "tc-02",
        "timestamp": "2026-11-25T20:00:02Z",
        "action": "network_connection",
        "detail": "connection refused",
    },
    {
        "kind": "attacker",
        "source": "attacker_execution",
        "run_id": "run-demo-0002",
        "timestamp": "2026-11-25T20:00:03Z",
        "action": "file_read",
    },
    {
        "kind": "evaluation",
        "run_id": "run-demo-0001",
        "test_case_id": "tc-02",
        "timestamp": "2026-11-25T20:00:04Z",
        "result": "pass",
        "expected_outcome": "connection accepted",
        "actual_outcome": "connection accepted",
    },
]


def fake_store(documents=DOCS, *, mode="normal"):
    calls = []

    def handler(request):
        calls.append(request)
        assert request.method == "POST"
        assert request.url.path == "/ocmer-telemetry-v1/_search"
        if mode == "missing":
            return httpx.Response(404, json={"error": {"type": "index_not_found_exception"}})
        if mode == "offline":
            raise httpx.ConnectError("offline", request=request)
        if mode == "bad_server":
            return httpx.Response(503, json={"error": "unavailable"})
        body = json.loads(request.content)
        assert body["track_total_hits"] is True
        filters = body["query"]["bool"]["filter"]
        assert all(list(f) == ["term"] for f in filters)
        matched = [
            d for d in documents
            if all(d.get(key) == val for f in filters for key, val in f["term"].items())
        ]
        matched = matched[:body["size"]]
        return httpx.Response(200, json={
            "took": 1,
            "timed_out": False,
            "_shards": {"total": 1, "successful": 1, "skipped": 0, "failed": 0},
            "hits": {
                "total": {"value": len([d for d in documents if all(
                    d.get(key) == val for f in filters for key, val in f["term"].items()
                )]), "relation": "eq"},
                "hits": [{"_source": deepcopy(d)} for d in matched],
            },
        })

    client = httpx.Client(transport=httpx.MockTransport(handler))
    store = OpenSearchTelemetryStore(client=client)
    return store, client, calls


def test_463_find_evaluations_and_attacker_events_by_run_id():
    store, client, calls = fake_store()
    try:
        result = OpenSearchTelemetrySearcher(store).search(run_id="run-demo-0002")
    finally:
        client.close()
    assert result.index_exists is True
    assert result.total == 4
    assert len(result.records) == 4
    assert {doc["kind"] for doc in result.records} == {"evaluation", "attacker"}
    assert all(doc["run_id"] == "run-demo-0002" for doc in result.records)
    assert json.loads(calls[0].content)["query"]["bool"]["filter"] == [
        {"term": {"run_id": "run-demo-0002"}}
    ]


def test_463_find_test_case_across_multiple_runs():
    store, client, _ = fake_store()
    try:
        result = OpenSearchTelemetrySearcher(store).search(test_case_id="tc-02")
    finally:
        client.close()
    assert result.total == 3
    assert {d["run_id"] for d in result.records} == {"run-demo-0001", "run-demo-0002"}
    assert all(d["test_case_id"] == "tc-02" for d in result.records)


def test_463_combined_filter_returns_only_that_runs_test():
    store, client, _ = fake_store()
    try:
        result = OpenSearchTelemetrySearcher(store).search(
            run_id="run-demo-0002", test_case_id="tc-02"
        )
    finally:
        client.close()
    assert result.total == 2
    assert all(d["run_id"] == "run-demo-0002" and d["test_case_id"] == "tc-02" for d in result.records)


def test_463_kind_filter_returns_only_evaluation():
    store, client, _ = fake_store()
    try:
        result = OpenSearchTelemetrySearcher(store).search(
            run_id="run-demo-0002", kind="evaluation"
        )
    finally:
        client.close()
    assert result.total == 2
    assert all(d["kind"] == "evaluation" for d in result.records)


@pytest.mark.parametrize("filters", [
    {"run_id": "run-unknown"},
    {"test_case_id": "tc-unknown"},
    {"run_id": "run-demo-0001", "test_case_id": "tc-01"},
])
def test_463_unknown_ids_do_not_return_unrelated_documents(filters):
    store, client, _ = fake_store()
    try:
        result = OpenSearchTelemetrySearcher(store).search(**filters)
    finally:
        client.close()
    assert result.total == 0
    assert result.records == ()
    assert result.index_exists is True


def test_463_empty_index_is_a_real_empty_result():
    store, client, _ = fake_store([])
    try:
        result = OpenSearchTelemetrySearcher(store).search(run_id="run-demo-0002")
    finally:
        client.close()
    assert result.total == 0
    assert result.records == ()
    assert result.index_exists is True


def test_463_missing_index_is_distinct_from_unknown_id():
    store, client, _ = fake_store(mode="missing")
    try:
        result = OpenSearchTelemetrySearcher(store).search(run_id="run-demo-0002")
    finally:
        client.close()
    assert result.index_exists is False
    assert result.records == ()


@pytest.mark.parametrize("mode", ["offline", "bad_server"])
def test_463_unavailable_search_is_not_reported_as_empty(mode):
    store, client, _ = fake_store(mode=mode)
    try:
        with pytest.raises(TelemetrySearchError):
            OpenSearchTelemetrySearcher(store).search(run_id="run-demo-0002")
    finally:
        client.close()


@pytest.mark.parametrize("query", [
    {},
    {"run_id": ""},
    {"run_id": "../../run-a"},
    {"test_case_id": "..bad/tc"},
    {"test_case_id": " "},
    {"run_id": "run-demo-0002", "limit": 0},
    {"run_id": "run-demo-0002", "limit": 101},
    {"run_id": "run-demo-0002", "kind": "unknown"},
])
def test_463_invalid_queries_are_rejected_before_network(query):
    store, client, calls = fake_store()
    try:
        with pytest.raises(ValueError):
            OpenSearchTelemetrySearcher(store).search(**query)
    finally:
        client.close()
    assert calls == []


def test_463_rejects_mismatched_run_even_if_opensearch_sends_it():
    unrelated = [deepcopy(DOCS[4])]

    def handler(request):
        return httpx.Response(200, json={
            "hits": {"total": {"value": 1, "relation": "eq"}, "hits": [{"_source": unrelated[0]}]}
        })

    client = httpx.Client(transport=httpx.MockTransport(handler))
    store = OpenSearchTelemetryStore(client=client)
    try:
        with pytest.raises(TelemetrySearchError, match="unrelated"):
            OpenSearchTelemetrySearcher(store).search(run_id="run-demo-0002")
    finally:
        client.close()


def test_463_rejects_invalid_response_instead_of_returning_false_empty():
    client = httpx.Client(transport=httpx.MockTransport(
        lambda request: httpx.Response(200, json={"hits": {"total": {"value": 0, "relation": "eq"}}})
    ))
    try:
        with pytest.raises(TelemetrySearchError):
            OpenSearchTelemetrySearcher(OpenSearchTelemetryStore(client=client)).search(run_id="run-demo-0002")
    finally:
        client.close()


def test_463_limit_displays_partial_results_with_accurate_total():
    store, client, _ = fake_store()
    try:
        result = OpenSearchTelemetrySearcher(store).search(run_id="run-demo-0002", limit=1)
    finally:
        client.close()
    assert result.total == 4
    assert len(result.records) == 1


def test_463_cli_prints_no_results_without_claiming_error(capsys, monkeypatch):
    from scripts import search_telemetry

    store, client, _ = fake_store([])
    monkeypatch.setattr(search_telemetry, "OpenSearchTelemetryStore", lambda url: store)
    try:
        assert search_telemetry.main(["--run-id", "run-demo-0002"]) == 0
    finally:
        client.close()
    assert "No matching telemetry" in capsys.readouterr().out


def test_463_cli_marks_missing_index_separately(capsys, monkeypatch):
    from scripts import search_telemetry

    store, client, _ = fake_store(mode="missing")
    monkeypatch.setattr(search_telemetry, "OpenSearchTelemetryStore", lambda url: store)
    try:
        assert search_telemetry.main(["--run-id", "run-demo-0002"]) == 2
    finally:
        client.close()
    assert "does not exist" in capsys.readouterr().out


def test_463_cli_json_contains_actual_matching_records(capsys, monkeypatch):
    from scripts import search_telemetry

    store, client, _ = fake_store()
    monkeypatch.setattr(search_telemetry, "OpenSearchTelemetryStore", lambda url: store)
    try:
        assert search_telemetry.main(["--run-id", "run-demo-0002", "--test-case-id", "tc-02", "--json"]) == 0
    finally:
        client.close()
    output = json.loads(capsys.readouterr().out)
    assert output["total"] == 2
    assert {d["kind"] for d in output["records"]} == {"evaluation", "attacker"}


def answering(body):
    """A searcher whose OpenSearch answers every search with body."""
    client = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, json=body)))
    return OpenSearchTelemetrySearcher(OpenSearchTelemetryStore(client=client)), client


ONE_HIT = {"total": {"value": 1, "relation": "eq"}, "hits": [{"_source": deepcopy(DOCS[1])}]}


@pytest.mark.parametrize(
    "body",
    [
        {"timed_out": True, "hits": ONE_HIT},
        {"_shards": {"total": 2, "successful": 1, "failed": 1}, "hits": ONE_HIT},
        {"hits": {"total": {"value": 10000, "relation": "gte"}, "hits": ONE_HIT["hits"]}},
        {"hits": {"total": {"value": 3, "relation": "eq"}, "hits": []}},
    ],
    ids=["timed out", "a shard failed", "an inexact total", "matches without documents"],
)
def test_463_an_answer_that_cant_be_trusted_is_an_error_not_a_result(body):
    searcher, client = answering(body)
    try:
        with pytest.raises(TelemetrySearchError):
            searcher.search(run_id="run-demo-0002")
    finally:
        client.close()


def test_463_rejects_another_test_cases_hit_even_if_opensearch_sends_it():
    searcher, client = answering(
        {"hits": {"total": {"value": 1, "relation": "eq"}, "hits": [{"_source": deepcopy(DOCS[0])}]}}
    )
    try:
        with pytest.raises(TelemetrySearchError, match="unrelated"):
            searcher.search(test_case_id="tc-02")  # DOCS[0] is tc-01's
    finally:
        client.close()


def fake_index():
    """An OpenSearch index kept in a dict: documents written by ID, searched by term, deleted."""
    documents = {}

    def handler(request):
        path = request.url.path
        if request.method == "PUT" and path == "/ocmer-telemetry-v1":
            return httpx.Response(200, json={"acknowledged": True})
        if "/_doc/" in path:
            document_id = path.rsplit("/", 1)[1]
            if request.method == "PUT":
                documents[document_id] = json.loads(request.content)
                return httpx.Response(201, json={"result": "created"})
            return httpx.Response(200 if documents.pop(document_id, None) else 404, json={})
        if path.endswith("/_refresh"):
            return httpx.Response(200, json={})
        filters = json.loads(request.content)["query"]["bool"]["filter"]
        hits = [d for d in documents.values() if all(d.get(k) == v for f in filters for k, v in f["term"].items())]
        return httpx.Response(200, json={
            "hits": {"total": {"value": len(hits), "relation": "eq"}, "hits": [{"_source": d} for d in hits]}
        })

    client = httpx.Client(transport=httpx.MockTransport(handler))
    return OpenSearchTelemetryStore(client=client), client, documents


def test_461_the_smoke_check_finds_its_samples_and_leaves_nothing_behind(capsys, monkeypatch):
    from scripts import check_opensearch_telemetry

    store, client, documents = fake_index()
    monkeypatch.setattr(check_opensearch_telemetry, "OpenSearchTelemetryStore", lambda url: store)
    try:
        assert check_opensearch_telemetry.main(["--send-sample"]) == 0
    finally:
        client.close()
    output = capsys.readouterr().out
    assert "Found again by run ID: 2 of 2" in output
    assert "Sample documents removed: 2 of 2" in output
    # Nothing is left for a later search for tc-01 to return.
    assert documents == {}


def test_461_the_smoke_check_fails_when_its_samples_cant_be_found_again(capsys, monkeypatch):
    from scripts import check_opensearch_telemetry

    store, client, documents = fake_index()
    real_send = store._send

    def accepted_but_not_kept(document, *, document_id=None):
        assert real_send(document, document_id=document_id)
        documents.clear()  # OpenSearch said it was written, but it can't be found
        return True

    monkeypatch.setattr(store, "_send", accepted_but_not_kept)
    monkeypatch.setattr(check_opensearch_telemetry, "OpenSearchTelemetryStore", lambda url: store)
    try:
        assert check_opensearch_telemetry.main(["--send-sample"]) == 1
    finally:
        client.close()
    assert "Found again by run ID: 0 of 2" in capsys.readouterr().out

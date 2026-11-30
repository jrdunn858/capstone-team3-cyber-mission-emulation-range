"""4.6.2: forward existing MVP telemetry to OpenSearch without losing the originals.

No PostgreSQL or Docker needed: the test source APIs and OpenSearch are mocked.
"""

from __future__ import annotations

import json
from copy import deepcopy

import httpx
import pytest

from ocmer.api.schemas import run_examples
from ocmer.services.opensearch_telemetry import OpenSearchTelemetryStore
from ocmer.services.telemetry_forwarder import RunTelemetryForwarder, TelemetrySourceError


RUN_ID = run_examples.RUN_DETAIL["run_id"]


def api_data(run_id=RUN_ID):
    run = deepcopy(run_examples.RUN_DETAIL)
    run["run_id"] = run_id
    events = deepcopy(run_examples.RUN_EVENTS)
    for event in events:
        event["run_id"] = run_id
    return run, events


def make_forwarder(run, events, *, failure_code=None, on_index=None):
    """Build two isolated HTTP fake services, keeping exact request records."""
    api_requests = []
    index_requests = []

    def api_handle(request):
        api_requests.append(str(request.url))
        if failure_code and request.url.path.endswith("/events"):
            return httpx.Response(failure_code, json={"detail": "failure"})
        if request.url.path == f"/api/runs/{run['run_id']}":
            return httpx.Response(200, json=run)
        if request.url.path == f"/api/runs/{run['run_id']}/events":
            return httpx.Response(200, json=events)
        return httpx.Response(404, json={"detail": "missing"})

    def index_handle(request):
        index_requests.append(request)
        if on_index is not None:
            return on_index(request)
        return httpx.Response(200 if request.method == "PUT" and request.url.path == "/ocmer-telemetry-v1" else 201)

    api_client = httpx.Client(transport=httpx.MockTransport(api_handle))
    index_client = httpx.Client(transport=httpx.MockTransport(index_handle))
    store = OpenSearchTelemetryStore(client=index_client)
    forwarder = RunTelemetryForwarder(store, client=api_client)
    return forwarder, api_client, index_client, api_requests, index_requests


def close_clients(*clients):
    for client in clients:
        client.close()


def indexed_documents(requests):
    return [(request.url.path, json.loads(request.content)) for request in requests if "/_doc/" in request.url.path]


def test_462_evaluations_and_attacker_events_reach_opensearch():
    run, events = api_data()
    fwd, api, index, api_calls, index_calls = make_forwarder(run, events)
    try:
        result = fwd.forward_run(RUN_ID)
    finally:
        close_clients(api, index)
    assert result.success
    assert (result.evaluations_indexed, result.attacker_events_indexed) == (2, 2)
    assert len(api_calls) == 2
    docs = indexed_documents(index_calls)
    assert len(docs) == 4
    assert {doc["kind"] for _, doc in docs} == {"evaluation", "attacker"}
    assert all(doc["run_id"] == RUN_ID for _, doc in docs)
    assert {doc["test_case_id"] for _, doc in docs} == {"tc-01", "tc-02"}
    assert all(request.method == "PUT" for request in index_calls if "/_doc/" in request.url.path)


def test_462_replaying_same_run_reuses_document_ids():
    run, events = api_data()
    fwd, api, index, _, indexed = make_forwarder(run, events)
    try:
        assert fwd.forward_run(RUN_ID).success
        paths_first = [path for path, _ in indexed_documents(indexed)]
        assert fwd.forward_run(RUN_ID).success
        paths_second = [path for path, _ in indexed_documents(indexed)][len(paths_first):]
    finally:
        close_clients(api, index)
    assert paths_first == paths_second
    assert len(paths_first) == 4
    assert len(set(paths_first)) == 4


def test_462_unknown_run_never_indexes_unrelated_data():
    run, events = api_data()
    fwd, api, index, _, indexed = make_forwarder(run, events)
    try:
        with pytest.raises(TelemetrySourceError):
            fwd.forward_run("run-does-not-exist")
    finally:
        close_clients(api, index)
    assert indexed == []


def test_462_run_mismatch_rejected_even_when_source_says_ok():
    run, events = api_data()
    run["run_id"] = "run-unrelated"
    calls = []

    def api_handle(request):
        if request.url.path.endswith("/events"):
            return httpx.Response(200, json=events)
        return httpx.Response(200, json=run)

    api_client = httpx.Client(transport=httpx.MockTransport(api_handle))
    index_client = httpx.Client(transport=httpx.MockTransport(lambda r: (calls.append(r), httpx.Response(201))[1]))
    try:
        fwd = RunTelemetryForwarder(OpenSearchTelemetryStore(client=index_client), client=api_client)
        with pytest.raises(TelemetrySourceError, match="different run"):
            fwd.forward_run(RUN_ID)
    finally:
        close_clients(api_client, index_client)
    assert calls == []


@pytest.mark.parametrize("invalid_event", [
    {"run_id": "run-other"},
    {"test_case_id": "tc-unknown"},
    {"action": "unsupported_action"},
    {"timestamp": "2026-10-05T14:02:12"},
    {"unexpected": "field"},
])
def test_462_invalid_attacker_telemetry_never_indexed(invalid_event):
    run, events = api_data()
    events[0].update(invalid_event)
    fwd, api, index, _, indexed = make_forwarder(run, events)
    try:
        result = fwd.forward_run(RUN_ID)
    finally:
        close_clients(api, index)
    assert result.invalid_skipped == 1
    assert result.attacker_events_indexed == 1
    assert len(indexed_documents(indexed)) == 3


def test_462_invalid_evaluation_not_indexed():
    run, events = api_data()
    run["test_cases"][0]["expected_outcome"] = ""
    fwd, api, index, _, indexed = make_forwarder(run, events)
    try:
        result = fwd.forward_run(RUN_ID)
    finally:
        close_clients(api, index)
    assert result.invalid_skipped == 1
    assert result.evaluations_indexed == 1
    assert {doc["test_case_id"] for _, doc in indexed_documents(indexed) if doc["kind"] == "evaluation"} == {"tc-02"}


def test_462_pending_and_not_run_are_not_published_as_evaluations():
    run, events = api_data()
    run["test_cases"][0]["result"] = "pending"
    run["test_cases"][1]["result"] = "not_run"
    fwd, api, index, _, indexed = make_forwarder(run, events)
    try:
        result = fwd.forward_run(RUN_ID)
    finally:
        close_clients(api, index)
    assert result.not_completed_skipped == 2
    assert result.evaluations_indexed == 0
    assert all(doc["kind"] == "attacker" for _, doc in indexed_documents(indexed))


def test_462_source_failure_occurs_before_any_indexing():
    run, events = api_data()
    fwd, api, index, _, indexed = make_forwarder(run, events, failure_code=503)
    try:
        with pytest.raises(TelemetrySourceError):
            fwd.forward_run(RUN_ID)
    finally:
        close_clients(api, index)
    assert indexed == []


def test_462_failed_ingestion_preserves_jsonl_original(tmp_path):
    run, events = api_data()
    path = tmp_path / "data" / "runs" / RUN_ID / "events.jsonl"
    path.parent.mkdir(parents=True)
    path.write_text("".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")
    original = path.read_bytes()
    source_events = [json.loads(line) for line in path.read_text().splitlines()]

    def reject_document(request):
        if request.url.path.endswith("/ocmer-telemetry-v1"):
            return httpx.Response(201)
        return httpx.Response(503)

    fwd, api, index, _, indexed = make_forwarder(run, source_events, on_index=reject_document)
    try:
        report = fwd.forward_run(RUN_ID)
    finally:
        close_clients(api, index)
    assert report.ingestion_failed == 4
    assert report.evaluations_indexed == report.attacker_events_indexed == 0
    assert path.read_bytes() == original
    assert len(indexed_documents(indexed)) == 4


def test_462_opensearch_disconnection_does_not_remove_source():
    run, events = api_data()

    def disconnected(request):
        if request.url.path.endswith("/ocmer-telemetry-v1"):
            raise httpx.ConnectError("offline", request=request)
        raise AssertionError("index should not be attempted")

    fwd, api, index, _, indexed = make_forwarder(run, events, on_index=disconnected)
    try:
        report = fwd.forward_run(RUN_ID)
    finally:
        close_clients(api, index)
    assert report.ingestion_failed == 4
    assert indexed  # attempted index setup only; source data still supplied


def test_462_bad_document_id_rejected_before_network():
    calls = []
    client = httpx.Client(transport=httpx.MockTransport(lambda r: (calls.append(r), httpx.Response(201))[1]))
    store = OpenSearchTelemetryStore(client=client)
    try:
        with pytest.raises(ValueError, match="document ID"):
            store.publish_evaluation({
                "run_id": "run-a",
                "test_case_id": "tc-01",
                "timestamp": "2026-11-12T10:00:00Z",
                "result": "pass",
                "expected_outcome": "ok",
            }, document_id="../../bad")
    finally:
        client.close()
    assert calls == []


def test_462_identical_events_are_kept_as_separate_documents():
    run, events = api_data()
    fwd, api, index, _, index_calls = make_forwarder(run, [events[0], deepcopy(events[0])])
    try:
        result = fwd.forward_run(RUN_ID)
    finally:
        close_clients(api, index)
    attacker_paths = {path for path, doc in indexed_documents(index_calls) if doc["kind"] == "attacker"}
    assert result.attacker_events_indexed == 2
    assert len(attacker_paths) == 2


def test_462_a_document_opensearch_refuses_makes_the_forward_unsuccessful():
    run, events = api_data()

    def refuse_documents(request):
        if "/_doc/" in request.url.path:
            return httpx.Response(400, json={"error": {"type": "strict_dynamic_mapping_exception"}})
        return httpx.Response(200)

    fwd, api, index, _, _ = make_forwarder(run, events, on_index=refuse_documents)
    try:
        result = fwd.forward_run(RUN_ID)
    finally:
        close_clients(api, index)
    assert result.ingestion_failed == 4
    assert not result.success


def test_462_with_opensearch_down_it_is_asked_once_not_for_every_document():
    run, events = api_data()

    def offline(request):
        raise httpx.ConnectError("offline", request=request)

    fwd, api, index, _, index_calls = make_forwarder(run, events, on_index=offline)
    try:
        result = fwd.forward_run(RUN_ID)
    finally:
        close_clients(api, index)
    # One attempt, then every document counts as failed instead of waiting for its own timeout.
    assert len(index_calls) == 1
    assert (result.evaluations_indexed, result.attacker_events_indexed, result.ingestion_failed) == (0, 0, 4)


@pytest.mark.parametrize("bad_id", ["", "../run-0001", "Run-0001", "run 0001"])
def test_462_an_invalid_run_id_is_refused_before_any_request(bad_id):
    run, events = api_data()
    fwd, api, index, api_calls, index_calls = make_forwarder(run, events)
    try:
        with pytest.raises(ValueError, match="Invalid run ID"):
            fwd.forward_run(bad_id)
    finally:
        close_clients(api, index)
    assert api_calls == [] and index_calls == []

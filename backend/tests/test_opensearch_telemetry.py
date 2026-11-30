"""Unit tests for Epic 4.6.1: index, validation, run linkage, outage resilience."""

from __future__ import annotations

import json

import httpx
import pytest
from pydantic import ValidationError

from ocmer.services.opensearch_telemetry import OpenSearchTelemetryStore

EVALUATION = {
    "run_id": "run-a",
    "test_case_id": "tc-01",
    "timestamp": "2026-11-12T10:00:00Z",
    "result": "fail",
    "expected_outcome": "Connection accepted",
    "actual_outcome": "Connection refused",
}
ATTACKER = {
    "source": "attacker_execution",
    "run_id": "run-b",
    "test_case_id": "tc-02",
    "timestamp": "2026-11-12T10:00:01Z",
    "action": "network_connection",
    "detail": "Connection attempted",
}


def store_with_transport(handler):
    client = httpx.Client(transport=httpx.MockTransport(handler))
    return OpenSearchTelemetryStore("http://localhost:9200", client=client), client


def test_461_configures_mapping_and_sends_both_types_with_run_and_test_ids():
    calls = []

    def handle(request):
        calls.append((request.method, request.url.path, json.loads(request.content)))
        return httpx.Response(200 if request.method == "PUT" else 201, json={"result": "created"})

    store, client = store_with_transport(handle)
    try:
        assert store.publish_evaluation(EVALUATION) is True
        assert store.publish_attacker(ATTACKER) is True
    finally:
        client.close()

    assert len(calls) == 3
    assert calls[0][0:2] == ("PUT", "/ocmer-telemetry-v1")
    assert calls[0][2]["mappings"]["dynamic"] == "strict"
    assert calls[0][2]["mappings"]["properties"]["run_id"]["type"] == "keyword"
    assert calls[0][2]["mappings"]["properties"]["test_case_id"]["type"] == "keyword"
    assert calls[1][2]["kind"] == "evaluation"
    assert calls[1][2]["run_id"] == "run-a"
    assert calls[1][2]["test_case_id"] == "tc-01"
    assert calls[2][2]["kind"] == "attacker"
    assert calls[2][2]["run_id"] == "run-b"
    assert calls[2][2]["test_case_id"] == "tc-02"


def test_461_different_runs_remain_distinguishable():
    sent = []

    def handle(request):
        if request.method == "POST":
            sent.append(json.loads(request.content))
        return httpx.Response(201, json={"result": "created"})

    store, client = store_with_transport(handle)
    try:
        assert store.publish_evaluation(EVALUATION)
        assert store.publish_evaluation({**EVALUATION, "run_id": "run-c", "test_case_id": "tc-03"})
    finally:
        client.close()
    assert [(doc["run_id"], doc["test_case_id"]) for doc in sent] == [
        ("run-a", "tc-01"), ("run-c", "tc-03")
    ]


@pytest.mark.parametrize("bad", [
    {**EVALUATION, "run_id": ""},
    {**EVALUATION, "test_case_id": ""},
    {**EVALUATION, "timestamp": "2026-11-12T10:00:00"},
    {**EVALUATION, "result": "success"},
    {**EVALUATION, "extra": "unexpected"},
])
def test_461_invalid_evaluation_is_rejected_before_network(bad):
    calls = []

    def handle(request):
        calls.append(request)
        return httpx.Response(201)

    store, client = store_with_transport(handle)
    try:
        with pytest.raises(ValidationError):
            store.publish_evaluation(bad)
    finally:
        client.close()
    assert calls == []


@pytest.mark.parametrize("bad", [
    {**ATTACKER, "action": "wrong_action"},
    {**ATTACKER, "run_id": ""},
    {**ATTACKER, "timestamp": "2026-11-12T10:00:00"},
    {**ATTACKER, "extra": "unexpected"},
])
def test_461_invalid_attacker_is_rejected_before_network(bad):
    calls = []

    def handle(request):
        calls.append(request)
        return httpx.Response(201)

    store, client = store_with_transport(handle)
    try:
        with pytest.raises(ValidationError):
            store.publish_attacker(bad)
    finally:
        client.close()
    assert calls == []


def test_461_unavailable_opensearch_does_not_raise():
    def handle(request):
        raise httpx.ConnectError("OpenSearch unavailable", request=request)

    store, client = store_with_transport(handle)
    try:
        assert store.publish_evaluation(EVALUATION) is False
        assert store.publish_attacker(ATTACKER) is False
    finally:
        client.close()


def test_461_opensearch_server_error_does_not_raise():
    store, client = store_with_transport(lambda _: httpx.Response(503))
    try:
        assert store.publish_evaluation(EVALUATION) is False
    finally:
        client.close()


def test_461_existing_index_is_accepted():
    def handle(request):
        if request.method == "PUT":
            return httpx.Response(400, json={"error": {"type": "resource_already_exists_exception"}})
        return httpx.Response(201)

    store, client = store_with_transport(handle)
    try:
        assert store.publish_evaluation(EVALUATION) is True
    finally:
        client.close()


def test_461_a_400_other_than_an_existing_index_leaves_it_not_ready():
    store, client = store_with_transport(
        lambda request: httpx.Response(400, json={"error": {"type": "mapper_parsing_exception"}})
    )
    try:
        assert store.ensure_index() is False
        assert store.publish_evaluation(EVALUATION) is False
    finally:
        client.close()


def test_461_documents_can_be_made_searchable_and_deleted():
    calls = []

    def handle(request):
        calls.append((request.method, request.url.path))
        return httpx.Response(404 if request.url.path.endswith("/gone") else 200, json={})

    store, client = store_with_transport(handle)
    try:
        assert store.refresh() is True
        assert store.delete_document("smoke-evaluation-run-a") is True
        assert store.delete_document("gone") is False
        with pytest.raises(ValueError):
            store.delete_document("../other-index")
    finally:
        client.close()
    assert calls == [
        ("POST", "/ocmer-telemetry-v1/_refresh"),
        ("DELETE", "/ocmer-telemetry-v1/_doc/smoke-evaluation-run-a"),
        ("DELETE", "/ocmer-telemetry-v1/_doc/gone"),
    ]


def test_461_a_refresh_or_delete_opensearch_refuses_is_reported():
    store, client = store_with_transport(lambda request: httpx.Response(503, json={"error": "unavailable"}))
    try:
        assert store.refresh() is False
        assert store.delete_document("smoke-evaluation-run-a") is False
    finally:
        client.close()

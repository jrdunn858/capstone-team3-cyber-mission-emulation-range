"""Contract tests for the dashboard API (task 5.1.1)."""

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel, ValidationError

from ocmer.api import examples
from ocmer.api.app import app
from ocmer.api.models import (
    ErrorResponse,
    KillRequest,
    KillResponse,
    RunDetail,
    RunEventsResponse,
    RunListResponse,
)
from ocmer.api.openapi_export import SCHEMA_PATH, render

client = TestClient(app)
schema = app.openapi()

DASHBOARD_ENDPOINTS = [
    ("get", "/api/runs", "200"),
    ("get", "/api/runs/{run_id}", "200"),
    ("get", "/api/runs/{run_id}/events", "200"),
    ("post", "/api/runs/{run_id}/kill", "202"),
]


@pytest.mark.parametrize(("method", "path", "success"), DASHBOARD_ENDPOINTS)
def test_endpoint_is_documented_with_example_response(method, path, success):
    operation = schema["paths"][path][method]

    content = operation["responses"][success]["content"]["application/json"]

    assert "example" in content


@pytest.mark.parametrize(
    ("method", "path"),
    [("get", "/api/runs/{run_id}"), ("get", "/api/runs/{run_id}/events"), ("post", "/api/runs/{run_id}/kill")],
)
def test_unknown_run_404_is_documented(method, path):
    assert "404" in schema["paths"][path][method]["responses"]


def test_kill_on_inactive_run_409_is_documented():
    assert "409" in schema["paths"]["/api/runs/{run_id}/kill"]["post"]["responses"]


@pytest.mark.parametrize(
    ("example", "model"),
    [
        (examples.RUN_LIST, RunListResponse),
        (examples.RUN_DETAIL, RunDetail),
        (examples.RUN_EVENTS, RunEventsResponse),
        (examples.KILL_REQUEST, KillRequest),
        (examples.KILL_ACCEPTED, KillResponse),
        (examples.RUN_NOT_FOUND, ErrorResponse),
        (examples.RUN_NOT_ACTIVE, ErrorResponse),
    ],
)
def test_example_matches_model(example: dict, model: type[BaseModel]):
    model.model_validate(example)


def test_test_case_result_rejects_unknown_outcome():
    bad = {**examples.RUN_DETAIL, "test_cases": [{**examples.RUN_DETAIL["test_cases"][0], "result": "passed"}]}

    with pytest.raises(ValidationError):
        RunDetail.model_validate(bad)


def test_kill_request_rejects_empty_reason():
    response = client.post("/api/runs/run-1/kill", json={"reason": ""})

    assert response.status_code == 422


@pytest.mark.parametrize(
    ("method", "url"),
    [("get", "/api/runs"), ("get", "/api/runs/run-1"), ("get", "/api/runs/run-1/events")],
)
def test_unimplemented_endpoints_return_501(method, url):
    assert client.request(method, url).status_code == 501


def test_committed_openapi_schema_is_current():
    committed = SCHEMA_PATH.read_text(encoding="utf-8")

    assert committed == render(), "Run `uv run python -m ocmer.api.openapi_export` and commit docs/api/openapi.json"

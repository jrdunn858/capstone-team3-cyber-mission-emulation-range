"""Scenario rejection logging checks. No database or Ollama needed."""

import json
from copy import deepcopy

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from ocmer.api.app import scenario_invalid
from ocmer.api.deps import get_conn
from ocmer.api.routes import scenarios
from ocmer.services.scenario_generation import load_template_catalog
from ocmer.services.scenario_validation import ScenarioValidationError
from fastapi.exceptions import RequestValidationError
from ocmer.api.app import invalid_request


@pytest.fixture
def client():
    test_app = FastAPI()
    test_app.add_exception_handler(
        ScenarioValidationError, scenario_invalid
    )
    test_app.add_exception_handler(
        RequestValidationError, invalid_request
    )
    test_app.include_router(scenarios.router)

    # Invalid scenarios must fail before any database operation.
    class NoDatabase:
        def __getattr__(self, name):
            raise AssertionError(
                f"Invalid scenario attempted database access: {name}"
            )

    test_app.dependency_overrides[get_conn] = lambda: NoDatabase()

    with TestClient(test_app) as test_client:
        yield test_client


@pytest.mark.parametrize(
    "endpoint",
    ["/api/scenarios/validate", "/api/scenarios"],
)
@pytest.mark.parametrize(
    "failure",
    ["missing_field", "unknown_field", "unknown_target"],
)
def test_invalid_scenario_is_rejected_and_logged(
    client, caplog, endpoint, failure
):
    catalog = load_template_catalog()
    candidate = deepcopy(catalog["templates"][0]["scenario"])

    if failure == "missing_field":
        del candidate["scenario_name"]
        expected_field = "scenario_name"
    elif failure == "unknown_field":
        candidate["unexpected"] = True
        expected_field = "unexpected"
    else:
        candidate["target_template"] = "unlisted-target"
        expected_field = "target_template"

    with caplog.at_level("WARNING", logger="uvicorn.error"):
        response = client.post(endpoint, json=candidate)

    assert response.status_code == 422
    body = response.json()
    assert any(
        error["path"] == expected_field
        for error in body["errors"]
    )

    prefix = "Scenario rejection: "
    records = [
        json.loads(record.getMessage()[len(prefix):])
        for record in caplog.records
        if record.getMessage().startswith(prefix)
    ]

    assert len(records) == 1
    record = records[0]

    assert record["event"] == "scenario_rejected"
    assert record["source"] == f"POST {endpoint}"
    assert record["scenario_id"] == candidate["scenario_id"]
    assert record["request_id"]
    assert record["request_id"] == response.headers["X-Request-ID"]
    assert record["reason"] == body["detail"]
    assert record["errors"] == body["errors"]

@pytest.mark.parametrize(
    "endpoint",
    ["/api/scenarios", "/api/scenarios/validate"],
)
def test_malformed_json_is_rejected_and_logged(
    client, caplog, endpoint
):
    with caplog.at_level("WARNING", logger="uvicorn.error"):
        response = client.post(
            endpoint,
            content='{"scenario_id":',
            headers={"Content-Type": "application/json"},
        )

    assert response.status_code == 422
    assert response.json()["detail"][0]["type"] == "json_invalid"

    prefix = "Scenario rejection: "
    records = [
        json.loads(record.getMessage()[len(prefix):])
        for record in caplog.records
        if record.getMessage().startswith(prefix)
    ]

    assert len(records) == 1
    record = records[0]
    assert record["source"] == f"POST {endpoint}"
    assert record["request_id"] == response.headers["X-Request-ID"]
    assert record["scenario_id"] is None
    assert any(
        error["type"] == "json_invalid"
        for error in record["errors"]
    )
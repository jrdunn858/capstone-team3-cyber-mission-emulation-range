"""AI scenario workflow tests. No running Ollama or database needed."""

import json
from copy import deepcopy

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from ocmer.api.routes import ollama
from ocmer.services.scenario_generation import load_template_catalog


@pytest.fixture
def client(monkeypatch):
    # Use the real router without the main app's database startup.
    test_app = FastAPI()
    test_app.include_router(ollama.router)

    monkeypatch.setattr(
        ollama.settings, "ollama_base_url", "http://ollama.test:11434"
    )
    monkeypatch.setattr(ollama.settings, "ollama_model", "test-model")

    with TestClient(test_app) as test_client:
        yield test_client


@pytest.fixture
def catalog():
    return load_template_catalog()


@pytest.fixture
def mock_ollama(monkeypatch):
    real_async_client = httpx.AsyncClient

    def install(handler):
        def create_client(**kwargs):
            return real_async_client(
                transport=httpx.MockTransport(handler),
                **kwargs,
            )

        monkeypatch.setattr(ollama.httpx, "AsyncClient", create_client)

    return install


def generation_response(output):
    return httpx.Response(
        200,
        json={
            "model": "test-model",
            "response": output,
            "done": True,
        },
    )


@pytest.mark.parametrize("index", [0, 1])
def test_supported_goal_generates_candidate(
    client, catalog, mock_ollama, index, tmp_path
):
    template = catalog["templates"][index]
    goal = template["supported_goals"][0]
    candidate = deepcopy(template["scenario"])
    candidate["scenario_id"] = f"scn-generated-{index}"
    candidate["scenario_name"] = "Generated baseline check"

    def handler(request):
        assert request.method == "POST"
        assert str(request.url) == "http://ollama.test:11434/api/generate"

        payload = json.loads(request.content)
        assert payload["model"] == "test-model"
        assert payload["stream"] is False
        assert payload["format"] == "json"
        assert json.dumps(goal) in payload["prompt"]
        assert json.dumps(catalog) in payload["prompt"]

        return generation_response(
            json.dumps(
                {
                    "supported": True,
                    "template_id": template["template_id"],
                    "candidate": candidate,
                }
            )
        )

    mock_ollama(handler)
    response = client.post("/api/ollama/scenario", json={"goal": goal})

    assert response.status_code == 200
    assert response.json() == {
        "model": "test-model",
        "template_id": template["template_id"],
        "candidate": candidate,
    }

    # A caller can export the candidate without the API wrapper.
    path = tmp_path / "candidate.json"
    path.write_text(json.dumps(response.json()["candidate"]), encoding="utf-8")
    assert json.loads(path.read_text(encoding="utf-8")) == candidate


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"goal": ""},
        {"goal": "   "},
        {"goal": 123},
        {"goal": "a" * 1001},
        {"goal": "Check the OS", "unexpected": True},
    ],
)
def test_invalid_goal_never_calls_ollama(client, mock_ollama, body):
    def handler(request):
        pytest.fail("Invalid input must not reach Ollama.")

    mock_ollama(handler)
    response = client.post("/api/ollama/scenario", json=body)

    assert response.status_code == 422


def test_unsupported_goal(client, mock_ollama):
    mock_ollama(
        lambda request: generation_response('{"supported": false}')
    )

    response = client.post(
        "/api/ollama/scenario",
        json={"goal": "Configure SSH password authentication"},
    )

    assert response.status_code == 422
    assert "not supported" in response.json()["detail"]


@pytest.mark.parametrize(
    "output",
    [
        "This is not JSON.",
        "[]",
        "{}",
        '{"supported": true}',
        '{"supported": false, "unexpected": true}',
        '{"supported": true, "template_id": "unknown", "candidate": {}}',
    ],
)
def test_invalid_model_response(client, mock_ollama, output):
    mock_ollama(lambda request: generation_response(output))

    response = client.post(
        "/api/ollama/scenario",
        json={"goal": "Check the target operating system"},
    )

    assert response.status_code == 502
    assert "candidate" not in response.json()


@pytest.mark.parametrize(
    "change",
    ["action", "config", "required_field", "selected_template"],
)
def test_invalid_candidate_is_not_returned(
    client, catalog, mock_ollama, change
):
    template = catalog["templates"][0]
    candidate = deepcopy(template["scenario"])

    if change == "action":
        candidate["test_cases"][0]["action"] = "An unapproved action"
    elif change == "config":
        candidate["environment_config"]["ssh_password_auth"] = "yes"
    elif change == "required_field":
        del candidate["scenario_id"]
    elif change == "selected_template":
        candidate = deepcopy(catalog["templates"][1]["scenario"])

    output = json.dumps(
        {
            "supported": True,
            "template_id": template["template_id"],
            "candidate": candidate,
        }
    )
    mock_ollama(lambda request: generation_response(output))

    response = client.post(
        "/api/ollama/scenario",
        json={"goal": "Check the target operating system"},
    )

    assert response.status_code == 502
    assert "candidate" not in response.json()


@pytest.mark.parametrize(
    ("error_class", "expected_status"),
    [
        (httpx.ConnectError, 503),
        (httpx.ReadTimeout, 504),
    ],
)
def test_service_failure(
    client, mock_ollama, error_class, expected_status
):
    def handler(request):
        raise error_class("Ollama unavailable", request=request)

    mock_ollama(handler)

    response = client.post(
        "/api/ollama/scenario",
        json={"goal": "Check the target operating system"},
    )

    assert response.status_code == expected_status


def test_missing_catalog(client, monkeypatch):
    def missing_catalog():
        raise FileNotFoundError("Catalog missing")

    monkeypatch.setattr(ollama, "load_template_catalog", missing_catalog)

    response = client.post(
        "/api/ollama/scenario",
        json={"goal": "Check the target operating system"},
    )

    assert response.status_code == 500
    assert "catalog could not be loaded" in response.json()["detail"]

@pytest.mark.parametrize(
    "failure",
    [
        "malformed_json",
        "missing_field",
        "unknown_template",
        "changed_action",
        "unsupported_goal",
    ],
)
def test_rejection_is_logged(
    client, catalog, mock_ollama, caplog, failure
):
    template = catalog["templates"][0]
    candidate = deepcopy(template["scenario"])
    template_id = template["template_id"]

    if failure == "missing_field":
        del candidate["scenario_name"]
    elif failure == "unknown_template":
        template_id = "unknown-template"
    elif failure == "changed_action":
        candidate["test_cases"][0]["action"] = "Unapproved action"

    if failure == "malformed_json":
        output = "{invalid JSON"
    elif failure == "unsupported_goal":
        output = '{"supported": false}'
    else:
        output = json.dumps(
            {
                "supported": True,
                "template_id": template_id,
                "candidate": candidate,
            }
        )

    mock_ollama(lambda request: generation_response(output))

    with caplog.at_level("WARNING", logger="uvicorn.error"):
        response = client.post(
            "/api/ollama/scenario",
            json={"goal": "Check the target operating system"},
        )

    expected_status = 422 if failure == "unsupported_goal" else 502
    assert response.status_code == expected_status
    assert "candidate" not in response.json()

    prefix = "Scenario rejection: "
    rejection_records = [
        json.loads(record.getMessage()[len(prefix):])
        for record in caplog.records
        if record.getMessage().startswith(prefix)
    ]

    assert len(rejection_records) == 1
    rejection = rejection_records[0]

    assert rejection["event"] == "scenario_rejected"
    assert rejection["source"] == "ollama.scenario"
    assert rejection["request_id"]
    assert rejection["request_id"] == response.headers["X-Request-ID"]
    assert rejection["reason"] == response.json()["detail"]

    if failure in {"missing_field", "changed_action"}:
        assert rejection["scenario_id"] == candidate["scenario_id"]
        assert rejection["template_id"] == template["template_id"]
        assert rejection["errors"]
        assert all(
            {"path", "message", "type"} <= issue.keys()
            for issue in rejection["errors"]
        )

    if failure == "missing_field":
        assert any(
            "scenario_name" in issue["message"]
            for issue in rejection["errors"]
        )


def test_valid_candidate_does_not_log_rejection(
    client, catalog, mock_ollama, caplog
):
    template = catalog["templates"][0]
    output = json.dumps(
        {
            "supported": True,
            "template_id": template["template_id"],
            "candidate": deepcopy(template["scenario"]),
        }
    )
    mock_ollama(lambda request: generation_response(output))

    with caplog.at_level("WARNING", logger="uvicorn.error"):
        response = client.post(
            "/api/ollama/scenario",
            json={"goal": template["supported_goals"][0]},
        )

    assert response.status_code == 200
    assert not any(
        record.getMessage().startswith("Scenario rejection: ")
        for record in caplog.records
    )
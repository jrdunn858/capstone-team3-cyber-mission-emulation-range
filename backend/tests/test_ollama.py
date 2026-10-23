import json
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from ocmer.api.app import app
from ocmer.api.routes import ollama


@pytest.fixture
def mock_ollama(monkeypatch):
    # Keep tests independent of your local settings and Ollama service.
    monkeypatch.setattr(
        ollama,
        "settings",
        SimpleNamespace(
            ollama_base_url="http://ollama.test:11434",
            ollama_model="test-model",
            ollama_timeout_seconds=10.0,
            ollama_generation_timeout_seconds=120.0,
        ),
    )

    real_async_client = httpx.AsyncClient

    def install(handler):
        def create_client(**kwargs):
            return real_async_client(
                transport=httpx.MockTransport(handler),
                **kwargs,
            )

        monkeypatch.setattr(ollama.httpx, "AsyncClient", create_client)

    return install


def test_generate_success(mock_ollama):
    def handler(request):
        assert request.method == "POST"
        assert str(request.url) == "http://ollama.test:11434/api/generate"
        assert json.loads(request.content) == {
            "model": "test-model",
            "prompt": "Say hello.",
            "stream": False,
        }
        return httpx.Response(
            200,
            json={
                "model": "test-model",
                "response": "Hello!",
                "done": True,
            },
        )

    mock_ollama(handler)

    with TestClient(app) as client:
        response = client.post(
            "/api/ollama/generate",
            json={"prompt": "Say hello."},
        )

    assert response.status_code == 200
    assert response.json() == {
        "model": "test-model",
        "response": "Hello!",
    }


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"prompt": ""},
        {"prompt": "   "},
        {"prompt": 123},
        {"prompt": "a" * 16001},
    ],
)
def test_invalid_prompt(body, mock_ollama):
    def handler(request):
        pytest.fail("Invalid prompts should not reach Ollama.")

    mock_ollama(handler)

    with TestClient(app) as client:
        response = client.post("/api/ollama/generate", json=body)

    assert response.status_code == 422
    assert response.json()["detail"]


def test_unavailable_service(mock_ollama):
    def handler(request):
        raise httpx.ConnectError("Service unavailable", request=request)

    mock_ollama(handler)

    with TestClient(app) as client:
        response = client.post(
            "/api/ollama/generate",
            json={"prompt": "Say hello."},
        )

    assert response.status_code == 503
    assert "Start the Ollama service" in response.json()["detail"]


def test_timeout(mock_ollama):
    def handler(request):
        raise httpx.ReadTimeout("Response timed out", request=request)

    mock_ollama(handler)

    with TestClient(app) as client:
        response = client.post(
            "/api/ollama/generate",
            json={"prompt": "Say hello."},
        )

    assert response.status_code == 504
    assert (
        "OCMER_OLLAMA_GENERATION_TIMEOUT_SECONDS"
        in response.json()["detail"]
    )


@pytest.mark.parametrize("upstream_status", [404, 500])
def test_ollama_http_error(upstream_status, mock_ollama):
    def handler(request):
        return httpx.Response(
            upstream_status,
            json={"error": "Model unavailable"},
        )

    mock_ollama(handler)

    with TestClient(app) as client:
        response = client.post(
            "/api/ollama/generate",
            json={"prompt": "Say hello."},
        )

    assert response.status_code == 502
    detail = response.json()["detail"]
    if upstream_status == 404:
        assert "ollama pull test-model" in detail
    else:
        assert "Check the Ollama logs" in detail


@pytest.mark.parametrize(
    "payload",
    [
        [],
        {},
        {"model": "test-model", "response": "Hello!", "done": False},
        {"model": "test-model", "response": 123, "done": True},
        {"model": "test-model", "response": "   ", "done": True},
        {"model": None, "response": "Hello!", "done": True},
        {"model": "", "response": "Hello!", "done": True},
        {
            "model": "test-model",
            "response": "Hello!",
            "done": True,
            "error": "Generation failed",
        },
    ],
)
def test_malformed_response(payload, mock_ollama):
    def handler(request):
        return httpx.Response(200, json=payload)

    mock_ollama(handler)

    with TestClient(app) as client:
        response = client.post(
            "/api/ollama/generate",
            json={"prompt": "Say hello."},
        )

    assert response.status_code == 502
    assert "invalid or empty response" in response.json()["detail"]


def test_invalid_json_response(mock_ollama):
    def handler(request):
        return httpx.Response(200, text="This is not JSON.")

    mock_ollama(handler)

    with TestClient(app) as client:
        response = client.post(
            "/api/ollama/generate",
            json={"prompt": "Say hello."},
        )

    assert response.status_code == 502
    assert "invalid or empty response" in response.json()["detail"]
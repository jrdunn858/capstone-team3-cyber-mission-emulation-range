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


# GET /api/ollama/status: the dashboard's System page shows whether Ollama answers and has the
# configured model (task 5.6.2).


def test_status_with_the_model_installed(mock_ollama):
    def handler(request):
        assert request.method == "GET"
        assert str(request.url) == "http://ollama.test:11434/api/tags"
        return httpx.Response(
            200,
            json={"models": [{"name": "other-model"}, {"name": "test-model"}]},
        )

    mock_ollama(handler)

    with TestClient(app) as client:
        response = client.get("/api/ollama/status")

    assert response.status_code == 200
    assert response.json() == {
        "connected": True,
        "model": "test-model",
        "model_available": True,
    }


@pytest.mark.parametrize("models", [[{"name": "other-model"}], []])
def test_status_without_the_model_installed(models, mock_ollama):
    def handler(request):
        return httpx.Response(200, json={"models": models})

    mock_ollama(handler)

    with TestClient(app) as client:
        response = client.get("/api/ollama/status")

    assert response.status_code == 200
    assert response.json() == {
        "connected": True,
        "model": "test-model",
        "model_available": False,
    }


def test_status_unavailable_service(mock_ollama):
    def handler(request):
        raise httpx.ConnectError("Service unavailable", request=request)

    mock_ollama(handler)

    with TestClient(app) as client:
        response = client.get("/api/ollama/status")

    assert response.status_code == 503
    assert response.json() == {"detail": "Could not connect to the Ollama service."}


@pytest.mark.parametrize("upstream_status", [404, 500])
def test_status_ollama_http_error(upstream_status, mock_ollama):
    def handler(request):
        return httpx.Response(upstream_status, json={"error": "Ollama failed"})

    mock_ollama(handler)

    with TestClient(app) as client:
        response = client.get("/api/ollama/status")

    assert response.status_code == 503


def test_status_timeout(mock_ollama):
    def handler(request):
        raise httpx.ReadTimeout("Response timed out", request=request)

    mock_ollama(handler)

    with TestClient(app) as client:
        response = client.get("/api/ollama/status")

    assert response.status_code == 504
    assert response.json() == {"detail": "Ollama took too long to respond."}


@pytest.mark.parametrize(
    "payload",
    [
        [],
        {},
        {"models": None},
        {"models": "test-model"},
        {"models": ["test-model"]},
        {"models": [{"size": 1}]},
        {"models": [{"name": None}]},
    ],
)
def test_status_malformed_model_list(payload, mock_ollama):
    def handler(request):
        return httpx.Response(200, json=payload)

    mock_ollama(handler)

    with TestClient(app) as client:
        response = client.get("/api/ollama/status")

    assert response.status_code == 502
    assert response.json() == {"detail": "Ollama returned an invalid model list."}


def test_status_invalid_json_response(mock_ollama):
    def handler(request):
        return httpx.Response(200, text="This is not JSON.")

    mock_ollama(handler)

    with TestClient(app) as client:
        response = client.get("/api/ollama/status")

    assert response.status_code == 502
    assert response.json() == {"detail": "Ollama returned an invalid model list."}


def test_generate_passes_an_answer_shape_and_options_on(mock_ollama):
    """A JSON schema as the format holds the answer to that shape, and the options set the context and
    randomness (3.7): both are sent to Ollama as they are."""
    schema = {"type": "object", "properties": {"answer": {"type": "string"}}, "required": ["answer"]}

    def handler(request):
        assert json.loads(request.content) == {
            "model": "test-model",
            "prompt": "Say hello.",
            "stream": False,
            "format": schema,
            "options": {"num_ctx": 8192, "temperature": 0.2},
        }
        return httpx.Response(200, json={"model": "test-model", "response": '{"answer": "Hello!"}', "done": True})

    mock_ollama(handler)

    with TestClient(app) as client:
        response = client.post(
            "/api/ollama/generate",
            json={"prompt": "Say hello.", "format": schema, "options": {"num_ctx": 8192, "temperature": 0.2}},
        )

    assert response.status_code == 200
    assert response.json() == {"model": "test-model", "response": '{"answer": "Hello!"}'}


@pytest.mark.parametrize(
    "body",
    [
        {"prompt": "Say hello.", "options": {"top_k": 5}},
        {"prompt": "Say hello.", "options": {"num_ctx": 10}},
        {"prompt": "Say hello.", "options": {"temperature": 3}},
        {"prompt": "Say hello.", "format": "xml"},
        {"prompt": "Say hello.", "format": ["json"]},
    ],
)
def test_unknown_options_or_formats_never_reach_ollama(body, mock_ollama):
    def handler(request):
        pytest.fail("A refused request should not reach Ollama.")

    mock_ollama(handler)

    with TestClient(app) as client:
        response = client.post("/api/ollama/generate", json=body)

    assert response.status_code == 422
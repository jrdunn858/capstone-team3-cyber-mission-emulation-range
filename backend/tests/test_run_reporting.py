import asyncio
import json
from unittest.mock import AsyncMock, patch

import pytest

from ocmer.api.routes import runs
from ocmer.api.schemas.ollama import OllamaGenerateResponse
from fastapi import HTTPException


@pytest.mark.parametrize(
    ("status", "results", "expected_counts"),
    [
        ("passed", ["passed"], {"passed": 1}),
        ("failed", ["failed"], {"failed": 1}),
        ("failed", ["passed", "failed"], {"passed": 1, "failed": 1}),
        ("killed", [], {}),
    ],
    ids=["successful", "failed", "partial", "killed-with-no-results"],
)
def test_summary_uses_recorded_outcomes(status, results, expected_counts):
    record = {
        "status": status,
        "duration_seconds": None,
        "test_cases": [{"result": result} for result in results],
        "cleanup_status": None,
        "peak_cpu_percent": None,
        "peak_memory_mb": None,
        "killed_at": "2026-12-09T21:00:00Z" if status == "killed" else None,
    }
    output = {
        "overview": f"Run ended as {status}.",
        "test_findings": [],
        "cleanup_summary": "Verification unavailable.",
        "limitations": ["Duration not recorded."],
    }
    generate = AsyncMock(
        return_value=OllamaGenerateResponse(
            model="mock", response=json.dumps(output)
        )
    )

    with patch.object(runs, "get_run_detail") as lookup, patch.object(
        runs, "generate_response", generate
    ):
        lookup.return_value.model_dump.return_value = record
        summary = asyncio.run(runs.generate_run_summary("demo", None))

    assert summary.model_dump() == output
    request = generate.await_args.args[0]
    facts = json.loads(request.prompt.split("Recorded facts:\n", 1)[1])
    assert facts["status"] == status
    assert facts["test_case_counts"] == expected_counts
    assert facts["was_killed"] == (status == "killed")

@pytest.mark.parametrize(
    ("status", "response_text", "expected_status", "expected_calls"),
    [
        ("passed", "invalid JSON", 502, 1),
        ("passed", '{"overview":"Missing fields"}', 502, 1),
        ("running", "", 409, 0),
    ],
    ids=["malformed-json", "missing-fields", "run-in-progress"],
)
def test_summary_errors(status, response_text, expected_status, expected_calls):
    record = {
        "status": status,
        "duration_seconds": None,
        "test_cases": [],
        "cleanup_status": None,
        "peak_cpu_percent": None,
        "peak_memory_mb": None,
        "killed_at": None,
    }
    generate = AsyncMock(
        return_value=OllamaGenerateResponse(model="mock", response=response_text)
    )

    with patch.object(runs, "get_run_detail") as lookup, patch.object(
        runs, "generate_response", generate
    ):
        lookup.return_value.model_dump.return_value = record

        with pytest.raises(HTTPException) as error:
            asyncio.run(runs.generate_run_summary("demo", None))

    assert error.value.status_code == expected_status
    assert generate.await_count == expected_calls

def test_summary_propagates_ollama_unavailable():
    record = {
        "status": "passed",
        "duration_seconds": None,
        "test_cases": [],
        "cleanup_status": None,
        "peak_cpu_percent": None,
        "peak_memory_mb": None,
        "killed_at": None,
    }
    generate = AsyncMock(
        side_effect=HTTPException(status_code=503, detail="Could not reach Ollama.")
    )

    with patch.object(runs, "get_run_detail") as lookup, patch.object(
        runs, "generate_response", generate
    ):
        lookup.return_value.model_dump.return_value = record

        with pytest.raises(HTTPException) as error:
            asyncio.run(runs.generate_run_summary("demo", None))

    assert error.value.status_code == 503
    generate.assert_awaited_once()
import httpx
from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel

from ocmer.api.schemas.ollama import (
    OllamaCandidateScenarioResponse,
    OllamaGenerateRequest,
    OllamaGenerateResponse,
)
from ocmer.config import settings
from ocmer.services.scenario_validator import (
    ScenarioValidationError,
    validate_candidate_scenario,
)

router = APIRouter(prefix="/api/ollama", tags=["ollama"])


class OllamaStatus(BaseModel):
    connected: bool
    model: str
    model_available: bool


@router.get("/status", response_model=OllamaStatus)
async def get_ollama_status() -> OllamaStatus:
    # Ask Ollama which models are installed.
    try:
        async with httpx.AsyncClient(
            timeout=settings.ollama_timeout_seconds,
            trust_env=False,
        ) as client:
            response = await client.get(
                f"{settings.ollama_base_url.rstrip('/')}/api/tags"
            )
            response.raise_for_status()
    except httpx.TimeoutException as exc:
        raise HTTPException(
            status_code=504,
            detail="Ollama took too long to respond.",
        ) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=503,
            detail="Could not connect to the Ollama service.",
        ) from exc

    try:
        data = response.json()
        models = data["models"]
        if not isinstance(models, list) or any(
            not isinstance(model, dict)
            or not isinstance(model.get("name"), str)
            for model in models
        ):
            raise ValueError("Invalid model list")
    except (ValueError, KeyError, TypeError) as exc:
        raise HTTPException(
            status_code=502,
            detail="Ollama returned an invalid model list.",
        ) from exc

    return OllamaStatus(
        connected=True,
        model=settings.ollama_model,
        model_available=any(
            model["name"] == settings.ollama_model for model in models
        ),
    )


@router.post("/generate", response_model=OllamaGenerateResponse)
async def generate_response(
    request: OllamaGenerateRequest,
) -> OllamaGenerateResponse:
    # Send the prompt using the configured model.
    try:
        async with httpx.AsyncClient(
            timeout=settings.ollama_generation_timeout_seconds,
            trust_env=False,
        ) as client:
            response = await client.post(
                f"{settings.ollama_base_url.rstrip('/')}/api/generate",
                json={
                    "model": settings.ollama_model,
                    "prompt": request.prompt,
                    "stream": False,
                },
            )
            response.raise_for_status()
    except httpx.TimeoutException as exc:
        raise HTTPException(
            status_code=504,
            detail=(
                "Ollama took too long to generate a response. "
                "Try a shorter prompt or increase "
                "OCMER_OLLAMA_GENERATION_TIMEOUT_SECONDS."
            ),
        ) from exc
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 404:
            detail = (
                "Ollama could not find the model or endpoint. "
                f"Run 'ollama pull {settings.ollama_model}' on the "
                "Ollama host and check OCMER_OLLAMA_BASE_URL."
            )
        else:
            detail = (
                f"Ollama returned HTTP {exc.response.status_code}. "
                "Check the Ollama logs and model configuration."
            )
        raise HTTPException(status_code=502, detail=detail) from exc
    except httpx.RequestError as exc:
        raise HTTPException(
            status_code=503,
            detail=(
                "Could not reach Ollama. Start the Ollama service "
                "and check OCMER_OLLAMA_BASE_URL."
            ),
        ) from exc

    # Check the response before returning it to the caller.
    try:
        data = response.json()
        if (
            not isinstance(data, dict)
            or data.get("error")
            or data.get("done") is not True
            or not isinstance(data.get("model"), str)
            or not data["model"].strip()
            or not isinstance(data.get("response"), str)
            or not data["response"].strip()
        ):
            raise ValueError("Invalid generation response")
    except (ValueError, TypeError) as exc:
        raise HTTPException(
            status_code=502,
            detail=(
                "Ollama returned an invalid or empty response. "
                "Check the Ollama logs and try again."
            ),
        ) from exc

    return OllamaGenerateResponse(
        model=data["model"],
        response=data["response"],
    )


@router.post("/plan-scenario", response_model=OllamaCandidateScenarioResponse)
async def plan_candidate_scenario(
    request: OllamaGenerateRequest,
) -> OllamaCandidateScenarioResponse:
    """Generate a candidate scenario with the AI planner and validate it (2.2.1)."""
    generated = await generate_response(request)
    return validate_generated_candidate_scenario(
        model=generated.model,
        response_text=generated.response,
    )


def validate_generated_candidate_scenario(
    model: str,
    response_text: str,
) -> OllamaCandidateScenarioResponse:
    """Validate an AI planner response string using the shared scenario validator (2.2.1)."""
    try:
        scenario = validate_candidate_scenario(response_text)
    except ScenarioValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=exc.to_dict(),
        ) from exc
    return OllamaCandidateScenarioResponse(
        model=model,
        scenario=scenario,
    )

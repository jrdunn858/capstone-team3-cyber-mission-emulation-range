import logging
from dataclasses import dataclass

import httpx
from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel
from uuid import uuid4
from ocmer.services.scenario_rejection import log_scenario_rejection

from ocmer.api.schemas.ai_scenarios import (
    ScenarioGenerateRequest,
    ScenarioGenerateResponse,
)
from ocmer.api.schemas.ollama import (
    OllamaCandidateScenarioResponse,
    OllamaGenerateRequest,
    OllamaGenerateResponse,
    OllamaOptions,
)
from ocmer.api.schemas.scenarios import Scenario
from ocmer.config import settings
from ocmer.services.scenario_generation import (
    AUTHORING_OPTIONS,
    InvalidScenarioOutputError,
    UnsupportedGoalError,
    authored_answer_schema,
    authoring_examples,
    build_authoring_prompt,
    build_scenario_prompt,
    load_authoring_policy,
    load_template_catalog,
    parse_authored_output,
    parse_scenario_output,
    with_template_fixed_fields,
    written_scenario,
)

from ocmer.services.scenario_validation import (
    InvalidCandidateError,
    ScenarioValidationError,
    validate_authored_candidate,
    validate_candidate,
    validate_candidate_scenario,
)

router = APIRouter(prefix="/api/ollama", tags=["ollama"])
logger = logging.getLogger("uvicorn.error")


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
    payload = {
        "model": settings.ollama_model,
        "prompt": request.prompt,
        "stream": False,
    }
    if request.format is not None:
        payload["format"] = request.format
    if request.options is not None:
        payload["options"] = request.options.model_dump(exclude_none=True)

    try:
        async with httpx.AsyncClient(
            timeout=settings.ollama_generation_timeout_seconds,
            trust_env=False,
        ) as client:
            response = await client.post(
                f"{settings.ollama_base_url.rstrip('/')}/api/generate",
                json=payload,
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


@router.post("/scenario", response_model=ScenarioGenerateResponse)
async def generate_scenario(
    request: ScenarioGenerateRequest,
) -> ScenarioGenerateResponse:
    request_id = str(uuid4())

    try:
        catalog = load_template_catalog()
    except (OSError, ValueError) as exc:
        raise HTTPException(
            status_code=500,
            detail="The scenario template catalog could not be loaded.",
        ) from exc

    prompt = build_scenario_prompt(request.goal, catalog)
    generated = await generate_response(
        OllamaGenerateRequest(prompt=prompt, format="json")
    )

    template_id = None
    candidate = None

    try:
        template_id, candidate = parse_scenario_output(
            generated.response, catalog
        )
        # The fixed fields, test case steps included, always come from the template (2.6.1).
        candidate, replaced = with_template_fixed_fields(
            candidate, template_id, catalog
        )
        if replaced:
            logger.info(
                "AI candidate for template %s: used the template's %s instead of the model's",
                template_id,
                ", ".join(replaced),
            )
        validate_candidate(candidate, template_id, catalog)
    except UnsupportedGoalError as exc:
        log_scenario_rejection(
            source="ollama.scenario",
            request_id=request_id,
            reason=str(exc),
        )
        raise HTTPException(
            status_code=422,
            detail=str(exc),
            headers={"X-Request-ID": request_id},
        ) from exc
    except (InvalidScenarioOutputError, InvalidCandidateError) as exc:
        scenario_id = (
            candidate.get("scenario_id")
            if isinstance(candidate, dict)
            else None
        )
        log_scenario_rejection(
            source="ollama.scenario",
            request_id=request_id,
            scenario_id=(
                scenario_id if isinstance(scenario_id, str) else None
            ),
            template_id=template_id,
            reason=str(exc),
            errors=(
                exc.errors
                if isinstance(exc, InvalidCandidateError)
                else ()
            ),
        )
        raise HTTPException(
            status_code=502,
            detail=str(exc),
            headers={"X-Request-ID": request_id},
        ) from exc
    except (OSError, ValueError) as exc:
        raise HTTPException(
            status_code=500,
            detail="The scenario validation configuration could not be loaded.",
        ) from exc

    return ScenarioGenerateResponse(
        model=generated.model,
        template_id=template_id,
        candidate=candidate,
    )


# Where a written draft's rejections are logged from (log_scenario_rejection's source).
WRITE_SOURCE = "ollama.write_scenario"


@dataclass(frozen=True)
class WrittenDraft:
    """A scenario the AI wrote for a goal (3.7), checked against the authoring policy and ready to save."""

    model: str
    scenario: Scenario


async def write_scenario(goal: str) -> WrittenDraft:
    """Have the AI write a scenario's test cases and steps for a goal, and check them (3.7).

    Not a route of its own: POST /api/scenarios/drafts calls it for a draft written by the AI. The
    model is told the authoring policy (data/ai/authoring-policy.json): what the target has, the
    settings and tool images it may choose, the limits and the examples. Its answer is held to the
    policy's shape by Ollama, the server fills in the fields that aren't the model's to write, and the
    draft must pass the scenario check and the policy's own (validate_authored_candidate).

    Answers like generate_scenario: 500 when the policy or an example it names can't be loaded,
    Ollama's own 502, 503 and 504, 422 with the AI's reason when it says the target can't check the
    goal, and 502 when its answer can't be used. Each refusal is logged as a scenario rejection.
    """
    request_id = str(uuid4())
    try:
        policy = load_authoring_policy()
        examples = authoring_examples(policy)
    except (OSError, ValueError) as exc:
        logger.error("The AI's authoring policy or one of its examples can't be loaded: %s", exc)
        raise HTTPException(
            status_code=500,
            detail="The AI's authoring policy could not be loaded.",
        ) from exc

    generated = await generate_response(
        OllamaGenerateRequest(
            prompt=build_authoring_prompt(goal, policy, examples),
            format=authored_answer_schema(policy),
            options=OllamaOptions(**AUTHORING_OPTIONS),
        )
    )

    candidate = None
    try:
        answer = parse_authored_output(generated.response)
        candidate = written_scenario(answer, policy)
        scenario = validate_authored_candidate(candidate, policy)
    except UnsupportedGoalError as exc:
        log_scenario_rejection(source=WRITE_SOURCE, request_id=request_id, reason=str(exc))
        raise HTTPException(
            status_code=422,
            detail=str(exc),
            headers={"X-Request-ID": request_id},
        ) from exc
    except (InvalidScenarioOutputError, InvalidCandidateError) as exc:
        log_scenario_rejection(
            source=WRITE_SOURCE,
            request_id=request_id,
            scenario_id=candidate.get("scenario_id") if isinstance(candidate, dict) else None,
            reason=str(exc),
            errors=exc.errors if isinstance(exc, InvalidCandidateError) else (),
        )
        raise HTTPException(
            status_code=502,
            detail=str(exc),
            headers={"X-Request-ID": request_id},
        ) from exc

    return WrittenDraft(model=generated.model, scenario=scenario)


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

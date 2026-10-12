import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ocmer.config import settings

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
            status_code=504, detail="Ollama took too long to respond."
        ) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=503, detail="Could not connect to the Ollama service."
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
            status_code=502, detail="Ollama returned an invalid model list."
        ) from exc

    return OllamaStatus(
        connected=True,
        model=settings.ollama_model,
        model_available=any(
            model["name"] == settings.ollama_model for model in models
        ),
    )
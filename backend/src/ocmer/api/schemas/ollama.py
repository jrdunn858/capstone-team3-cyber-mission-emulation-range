from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from ocmer.api.schemas.scenarios import Scenario


class OllamaOptions(BaseModel):
    """Model options Ollama takes with a request (3.7). Only these two are passed on."""

    model_config = ConfigDict(extra="forbid")

    num_ctx: int | None = Field(
        default=None,
        ge=512,
        le=131072,
        description="How many tokens of context the model gets. A prompt longer than this is cut from the start.",
    )
    temperature: float | None = Field(
        default=None, ge=0, le=2, description="How random the answer is; lower sticks closer to the prompt."
    )
    num_predict: int | None = Field(
        default=None,
        ge=1,
        le=131072,
        description="The most tokens the answer may have, so a model that doesn't stop can't run until the timeout.",
    )


class OllamaGenerateRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=16000)
    # "json" asks for any JSON. A JSON schema asks for JSON in that shape: Ollama holds the answer to it (3.7).
    format: Literal["json"] | dict[str, Any] | None = None
    options: OllamaOptions | None = None

    @field_validator("prompt")
    @classmethod
    def check_prompt(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Enter a prompt containing more than whitespace.")
        return value


class OllamaGenerateResponse(BaseModel):
    model: str
    response: str


class OllamaCandidateScenarioResponse(BaseModel):
    model: str
    scenario: Scenario

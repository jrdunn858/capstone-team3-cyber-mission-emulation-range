from typing import Literal

from pydantic import BaseModel, Field, field_validator

from ocmer.api.schemas.scenarios import Scenario


class OllamaGenerateRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=16000)
    format: Literal["json"] | None = None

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

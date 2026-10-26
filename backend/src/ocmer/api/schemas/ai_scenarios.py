"""Request and response contracts for AI scenario generation."""

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ScenarioGenerateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    goal: str = Field(min_length=1, max_length=1000)

    @field_validator("goal")
    @classmethod
    def check_goal(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Enter a goal containing more than whitespace.")
        return value


class ScenarioGenerateResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model: str
    template_id: str
    candidate: dict[str, Any]
"""The AI's authoring policy (3.7): data/ai/authoring-policy.json, as the backend reads it.

When Draft with AI writes a scenario's test cases and steps from a goal (POST /api/scenarios/drafts with
mode "write"), the policy says what the AI may use: the target's facts and commands, the settings, the
approved tool images, the limits on what it writes, and the examples it's shown. The prompt
(ocmer.services.scenario_generation) tells the model all of it, and the checks a written draft must pass
(ocmer.services.scenario_validation.validate_authored_candidate) hold it to the same file.
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ocmer.api.schemas.scenarios import (
    STEP_COMMAND_MAX,
    STEP_EXPECTED_OUTPUT_MAX,
    STEP_TIMEOUT_MAX,
    Profile,
    Replicas,
)


class _Strict(BaseModel):
    # A misspelled key in the policy file fails loudly instead of being ignored.
    model_config = ConfigDict(extra="forbid")


class PolicyTarget(_Strict):
    """What the target is, what it has and doesn't have, and what's true of it."""

    summary: str = Field(min_length=1)
    commands: list[str] = Field(min_length=1)
    missing_commands: list[str] = Field(default_factory=list)
    facts: list[str] = Field(default_factory=list)


class PolicyToolImage(_Strict):
    """A tool image an AI draft may name (2.6.2): any other is refused, though a person may name any."""

    image: str = Field(min_length=1)
    summary: str = Field(min_length=1)
    commands: list[str] = Field(min_length=1)
    missing_commands: list[str] = Field(default_factory=list)


class PolicyLimits(_Strict):
    """How much a written draft may hold. Each is at most what the scenario format allows."""

    max_test_cases: int = Field(ge=1)
    max_steps_per_test_case: int = Field(ge=1)
    max_step_seconds: int = Field(ge=1, le=STEP_TIMEOUT_MAX)
    max_total_step_seconds: int = Field(ge=1)
    max_command_chars: int = Field(ge=1, le=STEP_COMMAND_MAX)
    max_expected_output_chars: int = Field(ge=1, le=STEP_EXPECTED_OUTPUT_MAX)


class PolicyExample(_Strict):
    """One worked example in the prompt: a goal and the answer to it.

    With a file, the answer is that example scenario (data/examples/valid/<file>) in the answer's
    shape. Without one, it's a refusal, so supported must be false.
    """

    goal: str = Field(min_length=1)
    reason: str = Field(min_length=1)
    file: str | None = None
    supported: bool = True

    @model_validator(mode="after")
    def _a_refusal_has_no_file(self) -> "PolicyExample":
        if (self.file is None) == self.supported:
            raise ValueError("An example with a file is supported; one without a file is a refusal (supported false)")
        return self


class AuthoringPolicy(_Strict):
    """data/ai/authoring-policy.json."""

    policy_version: Literal["1.0"]
    review_status: str
    description: str
    target_template: str = Field(min_length=1)
    target: PolicyTarget
    # The profiles a written draft may choose, each with what it changes. All must be the format's.
    profiles: dict[Profile, str] = Field(min_length=1)
    replicas: list[Replicas] = Field(min_length=1)
    tool_images: list[PolicyToolImage] = Field(default_factory=list)
    limits: PolicyLimits
    examples: list[PolicyExample] = Field(default_factory=list)

    @property
    def tool_image_names(self) -> list[str]:
        return [tool.image for tool in self.tool_images]

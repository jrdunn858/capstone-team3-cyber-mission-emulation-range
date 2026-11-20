"""Scenario file schemas, mirroring data/scenario.schema.json.

The JSON Schema is the shared file contract. These models apply the same rules
in the backend and add the one rule JSON Schema cannot express: every test case
in a scenario must have a unique test_case_id, because run results, evaluation
results and attacker events (Epic 4) reference test cases by that ID.
"""

from collections import Counter
from typing import Annotated, Any, Literal, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    StrictInt,
    model_serializer,
    model_validator,
)

# IDs start with a letter or number and then only use letters, numbers, dots, dashes
# or underscores (e.g. "tc-01"), so they are safe to use in URLs and file names.
STABLE_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._-]*$"
# Needs at least one non-space character, so "   " doesn't count as filled in.
NOT_BLANK_PATTERN = r"\S"

# The longest each text can be, as in data/scenario.schema.json: its database column's size
# (0001_initial_schema.sql and 0007_test_step_pass_check.sql), so a scenario that passes these
# checks also fits the database. A scenario's configuration is saved as "<scenario_id> config" in
# a 100-character column, so the ID gets 93.
SCENARIO_ID_MAX = 93
NAME_MAX = 150
VULNERABILITY_ID_MAX = 50
VULNERABILITY_VERSION_MAX = 50
TEST_CASE_ID_MAX = 100
STEP_ACTION_TYPE_MAX = 50
STEP_COMMAND_MAX = 1000
STEP_EXPECTED_OUTPUT_MAX = 1000
EXIT_CODE_MIN = 0
EXIT_CODE_MAX = 255

StepActionType = Literal["CLI_COMMAND"]


class TestStep(BaseModel):
    """One executable command and the pass check (exit code, output text match, or both) used to evaluate it."""

    model_config = ConfigDict(extra="forbid")

    action_type: StepActionType = Field(
        description="Kind of step to execute against the target.",
    )
    command: str = Field(
        min_length=1,
        max_length=STEP_COMMAND_MAX,
        pattern=NOT_BLANK_PATTERN,
        description="Command to execute inside the target container.",
    )
    expected_exit_code: StrictInt | None = Field(
        default=None,
        ge=EXIT_CODE_MIN,
        le=EXIT_CODE_MAX,
        description="Exit code that counts as a pass for this step (0 to 255).",
    )
    expected_output: str | None = Field(
        default=None,
        min_length=1,
        max_length=STEP_EXPECTED_OUTPUT_MAX,
        pattern=NOT_BLANK_PATTERN,
        description="Text that the command output must contain for this step to pass.",
    )

    @model_validator(mode="after")
    def _require_pass_check(self) -> Self:
        if self.expected_exit_code is None and self.expected_output is None:
            raise ValueError(
                "Each step requires a pass check: set expected_exit_code, expected_output, or both."
            )
        return self

    @model_serializer(mode="wrap")
    def _omit_unset_pass_checks(self, handler: SerializerFunctionWrapHandler):
        return {key: value for key, value in handler(self).items() if value is not None}


class TestCase(BaseModel):
    """One action to perform against the target and the outcome expected from it."""

    # Reject fields that aren't in the schema, so typos like "expected_outcom" fail loudly.
    model_config = ConfigDict(extra="forbid")

    test_case_id: str = Field(
        min_length=1,
        max_length=TEST_CASE_ID_MAX,
        pattern=STABLE_ID_PATTERN,
        description=(
            "Stable identifier, unique within the scenario. Epic 4 results reference the test case by this ID, "
            "so keep it unchanged when the test case is edited."
        ),
        examples=["tc-01"],
    )
    action: str = Field(
        min_length=1, pattern=NOT_BLANK_PATTERN, description="What the test case does against the target."
    )
    expected_outcome: str = Field(
        min_length=1, pattern=NOT_BLANK_PATTERN, description="The result that counts as a pass for this test case."
    )
    steps: list[TestStep] | None = Field(
        default=None,
        description="Executable steps to run in order for this test case.",
    )

    @model_serializer(mode="wrap")
    def _omit_unset_steps(self, handler: SerializerFunctionWrapHandler):
        return {key: value for key, value in handler(self).items() if value is not None}


# JSON Schema can't check this one, so we do it here. Count each ID and report
# every one that shows up more than once.
def _require_unique_test_case_ids(test_cases: list[TestCase]) -> list[TestCase]:
    counts = Counter(test_case.test_case_id for test_case in test_cases)
    duplicates = [test_case_id for test_case_id, count in counts.items() if count > 1]
    if duplicates:
        raise ValueError(f"Duplicate test_case_id: {', '.join(duplicates)}. Each test case needs a unique ID.")
    return test_cases


class Vulnerability(BaseModel):
    """The vulnerability the scenario tests. Only id is optional."""

    model_config = ConfigDict(extra="forbid")

    id: str | None = Field(
        default=None,
        min_length=1,
        max_length=VULNERABILITY_ID_MAX,
        pattern=NOT_BLANK_PATTERN,
        description="Optional CVE or project-specific vulnerability identifier.",
    )
    name: str = Field(min_length=1, max_length=NAME_MAX, pattern=NOT_BLANK_PATTERN)
    version: str = Field(
        min_length=1,
        max_length=VULNERABILITY_VERSION_MAX,
        pattern=NOT_BLANK_PATTERN,
        description="Version of the vulnerability definition or capability under test.",
    )


class Scenario(BaseModel):
    """A scenario file. A scenario whose test cases share an ID is invalid."""

    model_config = ConfigDict(extra="forbid")

    # Only "1.0" exists right now. Bump this when the file format changes.
    scenario_format_version: Literal["1.0"] = Field(description="Version of this scenario file format.")
    scenario_id: str = Field(
        min_length=1,
        max_length=SCENARIO_ID_MAX,
        pattern=STABLE_ID_PATTERN,
        description="Stable identifier for the scenario.",
    )
    scenario_name: str = Field(
        min_length=1, max_length=NAME_MAX, pattern=NOT_BLANK_PATTERN, description="Human-readable scenario name."
    )
    description: str | None = None
    target_template: str = Field(
        min_length=1,
        pattern=NOT_BLANK_PATTERN,
        description="Target template ID from the environment-template catalog.",
    )
    vulnerability: Vulnerability
    environment_config: dict[str, str] = Field(
        description="String-to-string configuration values used to provision this scenario's target."
    )
    # Each item is checked as a TestCase first, then the whole list is checked for duplicate IDs.
    test_cases: Annotated[list[TestCase], AfterValidator(_require_unique_test_case_ids)] = Field(
        min_length=1, description="Test cases in execution order; each test_case_id must be unique."
    )

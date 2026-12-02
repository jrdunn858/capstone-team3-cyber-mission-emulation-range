"""Scenario file schemas, mirroring data/scenario.schema.json.

The JSON Schema is the shared file contract. These models apply the same rules
in the backend and add the one rule JSON Schema cannot express: every test case
in a scenario must have a unique test_case_id, because run results, evaluation
results and attacker events (Epic 4) reference test cases by that ID.
"""

from collections import Counter
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    StrictInt,
    field_validator,
    model_serializer,
    with_config,
)
# Pydantic depends on typing_extensions. Its TypedDict takes extra_items, which Python's own gets in 3.15.
from typing_extensions import TypedDict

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
# How long one step's command may run, in seconds, and how long it gets when the step doesn't say.
# The run's own time limit (OCMER_RUN_TIME_LIMIT_MINUTES, 5.14.4) still applies on top.
STEP_TIMEOUT_MIN = 1
STEP_TIMEOUT_MAX = 600
STEP_TIMEOUT_DEFAULT = 30

StepActionType = Literal["CLI_COMMAND"]

# The target profiles a run can start with: the range lifecycle's PROFILE_CONFIG_DIRS, where baseline
# and default share one configuration and lab has its own. test_scenario_validation.py keeps the two
# lists the same.
Profile = Literal["baseline", "default", "lab"]
# How many targets a run can start. Settings are text, so these are too.
Replicas = Literal["1", "2", "3", "4", "5"]


class TestStep(BaseModel):
    """One command a test case runs in the target, and how to tell it passed (2.6.1).

    The command runs with sh -c inside the target container, as root. It passes when it exits with
    expected_exit_code and, if expected_output is set, its standard output contains that text.
    """

    model_config = ConfigDict(extra="forbid")

    action_type: StepActionType = Field(
        description="The kind of step. CLI_COMMAND: a shell command run inside the target container.",
    )
    command: str = Field(
        min_length=1,
        max_length=STEP_COMMAND_MAX,
        pattern=NOT_BLANK_PATTERN,
        description="The command to run, with sh -c inside the target container, as root. Pipes and && work.",
    )
    expected_exit_code: StrictInt = Field(
        ge=EXIT_CODE_MIN,
        le=EXIT_CODE_MAX,
        description="The exit code that counts as a pass, 0 to 255. Most commands exit with 0 when they succeed.",
    )
    expected_output: str | None = Field(
        default=None,
        min_length=1,
        max_length=STEP_EXPECTED_OUTPUT_MAX,
        pattern=NOT_BLANK_PATTERN,
        description=(
            "Optional: text the command's standard output must contain for the step to pass, as written "
            "(case matters, and it's not a pattern). Errors count only if the command adds 2>&1."
        ),
    )
    timeout_seconds: StrictInt | None = Field(
        default=None,
        ge=STEP_TIMEOUT_MIN,
        le=STEP_TIMEOUT_MAX,
        description=(
            f"Optional: how long the command may run, in seconds, {STEP_TIMEOUT_MIN} to {STEP_TIMEOUT_MAX}; "
            f"{STEP_TIMEOUT_DEFAULT} when it's left out. A step that runs out of time is stopped, and its "
            "test case ends in error."
        ),
    )

    @property
    def time_limit_seconds(self) -> int:
        """How long the command may run: timeout_seconds, or the default when the step doesn't say."""
        return self.timeout_seconds if self.timeout_seconds is not None else STEP_TIMEOUT_DEFAULT

    def passes(self, exit_code: int, output: str) -> bool:
        """Whether a finished run of the command passed, from its exit code and its standard output.

        The exit code must be expected_exit_code, and the output must contain expected_output when the
        step sets one: plain text, case and all. Running the step is 2.6.3's part; this is how it
        decides, so every caller judges a step the same way.
        """
        if exit_code != self.expected_exit_code:
            return False
        return self.expected_output is None or self.expected_output in output

    # Leave out optional fields that aren't set, so a step reads back just as it was written.
    @model_serializer(mode="wrap")
    def _omit_unset_fields(self, handler: SerializerFunctionWrapHandler):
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
        description=(
            "Optional: the commands that check this test case, run in order. The test case passes when every "
            "step passes, and the first step that fails ends it. A test case with no steps isn't run, and its "
            "result says so."
        ),
    )

    # An empty list means no steps, the same as leaving steps out, so both read back the same way.
    @field_validator("steps")
    @classmethod
    def _no_steps_is_none(cls, steps: list[TestStep] | None) -> list[TestStep] | None:
        return steps or None

    @model_serializer(mode="wrap")
    def _omit_unset_steps(self, handler: SerializerFunctionWrapHandler):
        return {key: value for key, value in handler(self).items() if value is not None}


# Its own config, so the Scenario's extra="forbid" doesn't apply here: other settings are allowed, as text.
@with_config(ConfigDict(extra="allow"))
class EnvironmentConfig(TypedDict, total=False, extra_items=str):
    """A scenario's settings for its target: names and text values.

    A run reads profile and replicas. The others are saved with the scenario, and a run copies them
    onto its record. Both are optional: a run uses baseline and 1 when they're left out.
    """

    profile: Annotated[
        Profile,
        Field(description="Which configuration the target gets: baseline and default share one, lab has its own."),
    ]
    replicas: Annotated[Replicas, Field(description="How many targets the run starts, 1 to 5.")]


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
    environment_config: EnvironmentConfig = Field(
        description=(
            "Settings for the scenario's target, as names and text values. A run reads profile (baseline, "
            "default or lab) and replicas (1 to 5); other settings are saved with the scenario."
        )
    )
    # Each item is checked as a TestCase first, then the whole list is checked for duplicate IDs.
    test_cases: Annotated[list[TestCase], AfterValidator(_require_unique_test_case_ids)] = Field(
        min_length=1, description="Test cases in execution order; each test_case_id must be unique."
    )

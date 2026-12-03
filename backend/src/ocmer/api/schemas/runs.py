"""Request and response schemas for the dashboard API's run endpoints.

Field names follow the scenario schema, run records, and evaluation
results; change them here first and regenerate docs/api/openapi.json.

What a "run" is
---------------
A run is one execution of an approved scenario against a target environment.
It is the unit the dashboard lists, opens, compares and kills. Each run moves
through the system's components in order:

1. Scenario Builder: a user (or the AI planner, after human approval) defines a
   scenario: which target template to use, the vulnerability under test and the
   test cases to execute. Starting an approved scenario creates a run record
   with a unique run ID (status: pending).
2. Testing Center: provisions an isolated environment from the target template,
   executes each test case against it and monitors timing and resource usage
   (status: running). Attacker actions are written to the run's event log.
3. Evaluation Framework: records a pass/fail result for every test case and an
   overall result for the run (status: passed or failed).
4. Teardown: the Testing Center destroys the environment and verifies nothing
   was left behind; the cleanup result is stored on the run.

At any point while the run is pending or running, an operator can use the Kill
Switch to stop it (status: killed). The environment is still torn down, and the
results recorded up to that point are kept along with who killed it and why.
If the system itself fails (for example, the environment cannot be created),
the run ends with status error.

Running the same scenario again creates a new run, so comparing two runs shows
how the same test behaved in different environments or at different times.
"""

from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic_core import PydanticCustomError

from ocmer.api.schemas.scenarios import Profile
from ocmer.services import target_types
from ocmer.services.target_types import UnknownTargetType, get_target_type


class RunStatus(StrEnum):
    """Where a run is in its lifecycle. Only pending and running runs can be killed.

    A finished run gets the first status that applies, in this order:
    killed, error, failed, passed. A run is passed only if it has at least one
    test case and every test case passed, so missing results never count as success.
    """

    PENDING = "pending"  # Run record created; environment not started yet.
    RUNNING = "running"  # Environment is up and test cases are executing.
    PASSED = "passed"  # At least one test case, and every test case passed.
    FAILED = "failed"  # A test case failed, errored or did not run, or there were no results.
    KILLED = "killed"  # Stopped early by an operator with the kill switch.
    ERROR = "error"  # The system failed, e.g. the environment could not be created.


class TestCaseOutcome(StrEnum):
    """Result of one test case. A test case that did not complete is never pass.

    pending only appears while the run is pending or running; once the run
    finishes, every test case has one of the other values.
    """

    PENDING = "pending"  # Waiting to execute; the run is still pending or running.
    PASS = "pass"
    FAIL = "fail"
    NOT_RUN = "not_run"  # Skipped because the run ended first, e.g. it was killed.
    ERROR = "error"  # The test case could not be evaluated.


class CleanupStatus(StrEnum):
    VERIFIED = "verified"  # Teardown left no containers, networks or volumes behind.
    FAILED = "failed"  # Resources were still present after teardown.


class RunSummary(BaseModel):
    """One run as shown in the runs list."""

    run_id: str = Field(description="Unique run ID assigned when the run record is created (2.4.4).")
    scenario_id: str
    scenario_name: str
    target_template: str = Field(
        description=(
            "Target template from the Epic 1 catalog that the run's targets are built from, e.g. linux-basic: its "
            "scenario's, or the one the run was started with (1.8.1, 5.8.3)."
        )
    )
    status: RunStatus
    started_at: datetime | None = Field(description="UTC start time; null while the run is pending.")
    ended_at: datetime | None = Field(description="UTC end time; null while the run is pending or running.")
    duration_seconds: float | None = Field(
        description="Seconds from start to end, or to now for a running run; null if not started."
    )


class StepOutcome(StrEnum):
    """How one of a test case's steps turned out (2.6.4)."""

    PASS = "pass"  # It ran and its pass check passed.
    FAIL = "fail"  # It ran, and its exit code or output wasn't what the step expects.
    ERROR = "error"  # It couldn't run or finish: no container, out of time, too much output, or Docker failed.
    NOT_RUN = "not_run"  # An earlier step ended its test case, so it wasn't run.


class StepResult(BaseModel):
    """How one of a test case's steps turned out in this run (2.6.4).

    A test case's steps run in order, and the first one that doesn't pass ends it, so the steps after
    that one are not_run. Runs of one scenario on different settings can be compared step by step
    (5.8.1).
    """

    number: int = Field(ge=1, description="The step's number in its test case, from 1.")
    command: str = Field(description="The command the step runs.")
    run_in: Literal["target", "tool"] = Field(
        description="Where the step runs: the run's first target, or its tool container."
    )
    result: StepOutcome
    container: str | None = Field(description="The container it ran in; null if it didn't run.")
    exit_code: int | None = Field(
        description=(
            "The command's exit code; null if it didn't run, or didn't finish (it ran out of time, printed "
            "too much, or Docker couldn't run it)."
        )
    )
    duration_seconds: float | None = Field(description="How long it took; null if it didn't run.")
    summary: str | None = Field(
        description=(
            'How it ended, in words, as the test case\'s actual outcome says it: for example "Passed: ended '
            'with exit code 0, as expected (0.3 s)." Null if it didn\'t run.'
        )
    )
    output: str | None = Field(description="The end of its standard output; null if it printed none.")
    errors: str | None = Field(description="The end of its error output; null if it printed none.")


class TestCaseResult(BaseModel):
    """Result of one test case from the run's scenario"""

    test_case_id: str = Field(description="Stable test case ID from the scenario file.")
    action: str = Field(description="What the test case does, as written in the scenario file.")
    expected_outcome: str
    actual_outcome: str | None = Field(
        description="What was observed; null if the test case has not run or did not run."
    )
    result: TestCaseOutcome
    duration_seconds: float | None
    steps: list[StepResult] | None = Field(
        default=None,
        description=(
            "How each of its steps turned out, in order (2.6.4). An empty list for a test case with no steps; "
            "null until the test case has run, when the run ended before it ran, and for runs from before "
            "step results were saved."
        ),
    )


class RunDetail(RunSummary):
    """One run with everything the run detail page shows.

    A null measurement means it was not recorded, not zero, so the dashboard can
    show "Not recorded".
    """

    environment_config: dict[str, str] = Field(
        description=(
            "The settings the run ran with: the scenario's, copied onto the run when it's created, with "
            "profile and replicas as they were used for its environment (4.5.1), which a run started with "
            "other settings changes (5.8.3). Only profile, replicas and tool_image change the environment; "
            "the others are kept with the run. Two runs of one scenario can differ here, which is how a "
            "comparison of runs shows which change in the environment changed a result (5.8.1)."
        )
    )
    peak_cpu_percent: float | None = Field(
        ge=0,
        description=(
            "Highest CPU use during the run, as Docker reports it: percent of one CPU core, added up across "
            "the run's containers, so it can exceed 100. Null if not recorded."
        ),
    )
    peak_memory_mb: float | None = Field(
        ge=0,
        description=(
            "Highest memory use during the run in MB, added up across the run's containers. Null if not recorded."
        ),
    )
    cleanup_status: CleanupStatus | None = Field(description="Null until teardown has been verified.")
    cleanup_error: str | None = Field(
        description="When cleanup failed, what was left behind or why verification failed."
    )
    killed_by: str | None = Field(
        description="Who used the kill switch; null unless the run was killed or a kill is in progress."
    )
    killed_at: datetime | None
    kill_reason: str | None
    error_reason: str | None = Field(
        description=(
            "Why the run ended as error, for example that its environment couldn't be started. Null for "
            "every other status, and for an error run that recorded no reason."
        )
    )
    test_cases: list[TestCaseResult] = Field(
        description="Every test case in the run's scenario, in scenario order, including ones not yet executed."
    )


class AttackerEvent(BaseModel):
    """One timestamped attacker action from the run's event log (4.4)."""

    timestamp: datetime
    run_id: str
    test_case_id: str | None = Field(description="Test case the action belongs to, when applicable.")
    action: str
    detail: str | None = None


MAX_RUNS_TO_COMPARE = 4
"""The most settings one request can run a scenario with (5.8.4). Its runs go one after another, and
each has the run time limit from when it's created, so a few keep the last one well inside it."""


class RunSettings(BaseModel):
    """Settings for one run of a scenario in place of its own (5.8.3).

    Leave one out, or send null, to keep the scenario's own: its target template, and its
    environment_config's profile and replicas, or baseline and 1 when it has none. The tool image is
    always the scenario's own, since it's part of what was approved.
    """

    model_config = ConfigDict(extra="forbid")

    target_template: str | None = Field(
        default=None,
        description=(
            "Which target type the run's targets are (1.8.1), for example linux-ssh: one of the target type "
            "catalog's, which GET /api/scenarios/schema lists under target_template. Null or left out: the "
            "scenario's own."
        ),
    )
    profile: Profile | None = Field(
        default=None,
        description=(
            "Which configuration the run's targets get: baseline (default means the same) or lab. Null or "
            "left out: the scenario's own."
        ),
    )
    replicas: int | None = Field(
        default=None, ge=1, le=5, description="How many targets the run starts, 1 to 5. Null or left out: the scenario's own."
    )

    @field_validator("target_template")
    @classmethod
    def _a_target_type(cls, target_template: str | None) -> str | None:
        """Only a target type from the catalog (TARGET_TYPES), as it is when the request comes."""
        if target_template is not None:
            try:
                get_target_type(target_template)
            except UnknownTargetType:
                known = ", ".join(sorted(target_types.TARGET_TYPES))
                raise PydanticCustomError(
                    "unknown_target_template",
                    "Unknown target template {given}; expected one of: {known}",
                    {"given": repr(target_template), "known": known},
                ) from None
        return target_template


class RunsToCompareRequest(BaseModel):
    """Run an approved scenario once with each of these settings, to compare the runs (5.8.4)."""

    model_config = ConfigDict(extra="forbid")

    settings: list[RunSettings] = Field(
        min_length=2,
        max_length=MAX_RUNS_TO_COMPARE,
        description=(
            f"2 to {MAX_RUNS_TO_COMPARE} settings, each as for one run (see RunSettings), in the order to run "
            "them. No two may give the same environment, the same target template, profile configuration and "
            "replicas, once the scenario's own settings fill in what's left out (default and baseline are the "
            "same profile)."
        ),
    )


class RunsToCompare(BaseModel):
    """The runs a request to compare settings created (5.8.4)."""

    runs: list[RunSummary] = Field(
        description=(
            "The new runs, all pending, in the order of the settings. They're carried out one after another; "
            "read each one (GET /api/runs/{run_id}) to follow it."
        )
    )


class KillRequest(BaseModel):
    # Spaces at either end are removed first, so a reason of only spaces is rejected.
    model_config = ConfigDict(str_strip_whitespace=True)

    reason: str = Field(min_length=1, max_length=500)
    requested_by: str = Field(default="operator", min_length=1, max_length=100)


class KillResponse(BaseModel):
    """The run's kill record, once its environment has been torn down."""

    run_id: str
    status: RunStatus = Field(
        description=(
            "killed, or still pending or running when another kill request for the run is stopping it. "
            "The kill record is that request's."
        )
    )
    killed_by: str
    killed_at: datetime
    kill_reason: str

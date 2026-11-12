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

from pydantic import BaseModel, ConfigDict, Field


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
    target_template: str = Field(description="Target template from the Epic 1 catalog, e.g. linux-basic.")
    status: RunStatus
    started_at: datetime | None = Field(description="UTC start time; null while the run is pending.")
    ended_at: datetime | None = Field(description="UTC end time; null while the run is pending or running.")
    duration_seconds: float | None = Field(
        description="Seconds from start to end, or to now for a running run; null if not started."
    )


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


class RunDetail(RunSummary):
    """One run with everything the run detail page shows.

    A null measurement means it was not recorded, not zero, so the dashboard can
    show "Not recorded".
    """

    environment_config: dict[str, str] = Field(
        description=(
            "The settings the scenario asks for, copied onto the run when it's created. Nothing applies them "
            "to the target yet. Two runs of the same template can differ here, which is how run comparison "
            "and failure tracing will show which environment change broke a test."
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

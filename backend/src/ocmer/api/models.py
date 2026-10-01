"""Request and response models for the dashboard API (task 5.1.1).

These models are the contract between the FastAPI backend and the Vue dashboard.
Field names follow the scenario schema (2.1), run records (2.4) and evaluation
results (4.1); change them here first and regenerate docs/api/openapi.json.
"""

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, Field


class RunStatus(StrEnum):
    """Lifecycle state of a run. pending and running are the active states."""

    PENDING = "pending"
    RUNNING = "running"
    PASSED = "passed"
    FAILED = "failed"
    KILLED = "killed"
    ERROR = "error"


ACTIVE_RUN_STATUSES = frozenset({RunStatus.PENDING, RunStatus.RUNNING})


class TestCaseOutcome(StrEnum):
    """Evaluation result of one test case. A test that did not complete is never pass."""

    __test__ = False  # Not a pytest test class.

    PASS = "pass"
    FAIL = "fail"
    NOT_RUN = "not_run"
    ERROR = "error"


class CleanupStatus(StrEnum):
    VERIFIED = "verified"
    FAILED = "failed"


class RunSummary(BaseModel):
    """One row of the runs list."""

    run_id: str = Field(description="Unique run ID assigned when the run record is created (2.4.4).")
    scenario_id: str
    scenario_name: str
    target_template: str = Field(description="Target template from the Epic 1 catalog, e.g. linux-basic.")
    status: RunStatus
    started_at: datetime | None = Field(description="UTC start time; null while the run is pending.")
    ended_at: datetime | None = Field(description="UTC end time; null while the run is active.")
    duration_seconds: float | None = Field(
        description="Elapsed seconds from start to end, or to now for a running run; null if not started."
    )


class RunListResponse(BaseModel):
    runs: list[RunSummary] = Field(description="Run summaries, newest first. Empty when no runs exist.")


class TestCaseResult(BaseModel):
    """Result of one test case defined in the run's scenario (2.1.2)."""

    __test__ = False  # Not a pytest test class.

    test_case_id: str = Field(description="Stable test case ID from the scenario file.")
    name: str
    expected_outcome: str
    actual_outcome: str | None = Field(description="What was observed; null if the test case did not run.")
    result: TestCaseOutcome
    duration_seconds: float | None


class CleanupResult(BaseModel):
    """Post-teardown verification result (1.4, 4.3)."""

    status: CleanupStatus
    leftover_resources: list[str] = Field(
        default_factory=list, description="Containers, networks or volumes still present after teardown."
    )
    error: str | None = None


class RunMetrics(BaseModel):
    """Timing and resource usage. A null value means it was not recorded, not zero."""

    duration_seconds: float | None
    peak_cpu_percent: float | None
    peak_memory_mb: float | None
    cleanup: CleanupResult | None = Field(description="Null until teardown has been verified.")


class TerminationRecord(BaseModel):
    """Who stopped a run with the kill switch, when and why."""

    requested_by: str
    requested_at: datetime
    reason: str


class RunDetail(RunSummary):
    test_cases: list[TestCaseResult]
    metrics: RunMetrics
    termination: TerminationRecord | None = Field(description="Present only on killed runs.")


class AttackerEvent(BaseModel):
    """One timestamped attacker action from the run's JSON Lines log (4.4)."""

    timestamp: datetime
    run_id: str
    test_case_id: str | None = Field(description="Test case the action belongs to, when applicable.")
    action: str
    detail: str | None = None


class RunEventsResponse(BaseModel):
    run_id: str
    events: list[AttackerEvent] = Field(
        description="Events oldest first. Empty when the run has no events or no log file."
    )


class KillRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=500)
    requested_by: str = Field(default="operator", min_length=1, max_length=100)


class KillResponse(BaseModel):
    """Kill accepted. The run's status changes to killed once the Testing Center has stopped it."""

    run_id: str
    status: RunStatus = Field(description="Status at the time the request was accepted.")
    termination: TerminationRecord


class ErrorResponse(BaseModel):
    detail: str

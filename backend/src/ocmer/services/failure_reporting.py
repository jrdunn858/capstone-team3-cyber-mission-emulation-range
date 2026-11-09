"""Epic 4.5.3/4.5.4: retrieve failed tests with run-specific configuration.

Uses the existing single-run database query. Never reads the current scenario
or attempts to supply missing values from another execution.
"""

from __future__ import annotations

from typing import Any

import psycopg
from pydantic import BaseModel, Field

from ocmer.api.schemas.runs import (
    RunDetail,
    RunStatus,
    RunSummary,
    TestCaseOutcome,
    TestCaseResult,
)
from ocmer.db.run_queries import get_run_detail


class FailureRunNotFound(LookupError):
    """The run ID is unknown."""


class FailureTestNotFound(LookupError):
    """The specified test did not fail in this run."""


class FailureReportConflict(ValueError):
    """The run has not finished with a failed result."""


class FailureReportIntegrityError(ValueError):
    """A retrieved record does not match the requested run."""


class FailureEnvironment(BaseModel):
    """Reproduction settings captured on the run, with completeness explicit."""

    target_template: str | None
    settings: dict[str, str] | None = Field(
        description="Run's saved settings, or null when no settings were captured."
    )
    complete: bool = Field(
        description="True only when target template, Docker profile and replica count are known."
    )
    missing_fields: list[str] = Field(
        description="Missing or unusable reproduction settings; never filled with defaults."
    )


class FailureContextReport(BaseModel):
    """A failed run and its individual failures, from that one run only."""

    run: RunSummary
    environment: FailureEnvironment
    failed_tests: list[TestCaseResult]
    not_run_tests: list[TestCaseResult] = Field(
        description="Tests not executed before this run ended; separate from actual failures."
    )


class FailureCaseContext(BaseModel):
    """One failed test and its own run's environment."""

    run: RunSummary
    environment: FailureEnvironment
    failed_test: TestCaseResult


def _saved_environment(run: RunDetail) -> FailureEnvironment:
    # The run detail query reads a saved snapshot, NOT the latest scenario.
    raw: Any = run.environment_config
    config = dict(raw) if isinstance(raw, dict) and raw else None
    missing: list[str] = []

    template = run.target_template.strip() if isinstance(run.target_template, str) else ""
    if not template:
        missing.append("target_template")

    if config is None:
        missing.append("environment_config")
    else:
        profile = config.get("profile", "")
        if not isinstance(profile, str) or not profile.strip():
            missing.append("environment_config.profile")

        replicas = config.get("replicas", "")
        try:
            count = int(replicas)
            if count < 1 or str(count) != str(replicas).strip():
                raise ValueError("invalid replica count")
        except (TypeError, ValueError):
            missing.append("environment_config.replicas")

    return FailureEnvironment(
        target_template=template or None,
        settings=config,
        complete=not missing,
        missing_fields=missing,
    )


def failure_context_from_run(
    run: RunDetail, *, expected_run_id: str | None = None
) -> FailureContextReport:
    """Construct a failure report without ever combining data from two runs."""
    if not run.run_id or (expected_run_id is not None and run.run_id != expected_run_id):
        raise FailureReportIntegrityError("Run association could not be verified")
    if run.status != RunStatus.FAILED:
        raise FailureReportConflict(f"Run {run.run_id!r} is {run.status}; expected failed")

    ids = [test.test_case_id for test in run.test_cases]
    if len(ids) != len(set(ids)):
        raise FailureReportIntegrityError("Run contains duplicate test-case IDs")

    failures = [
        test for test in run.test_cases
        if test.result in (TestCaseOutcome.FAIL, TestCaseOutcome.ERROR)
    ]
    not_run = [test for test in run.test_cases if test.result == TestCaseOutcome.NOT_RUN]

    return FailureContextReport(
        run=RunSummary.model_validate(run.model_dump()),
        environment=_saved_environment(run),
        failed_tests=failures,
        not_run_tests=not_run,
    )


def get_failure_context(
    conn: psycopg.Connection, run_id: str
) -> FailureContextReport:
    """Retrieve one run's failures and environment from a single database lookup."""
    if not isinstance(run_id, str) or not run_id.strip():
        raise FailureRunNotFound("Unknown run")

    run = get_run_detail(conn, run_id)
    if run is None:
        raise FailureRunNotFound("Unknown run")
    return failure_context_from_run(run, expected_run_id=run_id)


def get_failure_case_context(
    conn: psycopg.Connection, run_id: str, test_case_id: str
) -> FailureCaseContext:
    """Retrieve one failed/errored test from the requested run, not another run."""
    report = get_failure_context(conn, run_id)
    if not isinstance(test_case_id, str) or not test_case_id.strip():
        raise FailureTestNotFound("No matching failed test in this run")

    for test in report.failed_tests:
        if test.test_case_id == test_case_id:
            return FailureCaseContext(
                run=report.run,
                environment=report.environment,
                failed_test=test,
            )
    raise FailureTestNotFound("No matching failed test in this run")

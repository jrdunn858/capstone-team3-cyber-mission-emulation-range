
"""Epic 4.5: run-specific environment snapshots and result tracing.

A run's scenario settings are initially copied by ocmer.db.runs.create_run().
The provisioning path records the resolved Docker profile and replica count
in the same run row before creating containers.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping

import psycopg

from ocmer.api.schemas.runs import RunDetail, TestCaseOutcome
from ocmer.db.run_queries import get_run_detail


class EnvironmentTraceError(ValueError):
    """An environment setting or run/test association is invalid."""


class EnvironmentTraceNotFound(LookupError):
    """A requested run or test case does not exist in that run."""


@dataclass(frozen=True)
class EnvironmentSnapshot:
    run_id: str
    scenario_id: str
    target_template: str
    settings: Mapping[str, str]


@dataclass(frozen=True)
class TestEnvironmentTrace:
    run_id: str
    test_case_id: str
    result: TestCaseOutcome
    expected_outcome: str
    actual_outcome: str | None
    environment: EnvironmentSnapshot


def record_provisioning_settings(
    conn: psycopg.Connection,
    run_id: str,
    *,
    profile: str,
    replicas: int,
) -> None:
    """Save resolved lifecycle settings in this pending run's snapshot.

    Preserve scenario settings, but overwrite profile and replicas with the
    values actually requested for provisioning, including CLI overrides.
    Running and finished runs cannot be updated.
    """
    if not isinstance(run_id, str) or not run_id.strip():
        raise EnvironmentTraceError("A run ID is required")

    if not isinstance(profile, str) or not profile.strip():
        raise EnvironmentTraceError(
            "A nonempty provisioning profile is required"
        )

    if (
        isinstance(replicas, bool)
        or not isinstance(replicas, int)
        or replicas < 1
    ):
        raise EnvironmentTraceError(
            "Replicas must be a positive integer"
        )

    settings = {
        "profile": profile,
        "replicas": str(replicas),
    }

    row = conn.execute(
        """
        UPDATE ocmer.scenario_executions
        SET environment_settings_snapshot =
            environment_settings_snapshot || %s::jsonb
        WHERE run_key = %s
          AND status = 'pending'
          AND killed_at IS NULL
        RETURNING run_key
        """,
        (json.dumps(settings), run_id),
    ).fetchone()

    if row is None:
        raise EnvironmentTraceError(
            f"Run {run_id!r} is missing or no longer pending; "
            "configuration was not changed"
        )


def snapshot_from_run(run: RunDetail) -> EnvironmentSnapshot:
    """Read captured settings without substituting another run's values."""
    if not run.run_id or not run.target_template.strip():
        raise EnvironmentTraceError(
            "Run ID and target template must be recorded"
        )

    if run.environment_config is None:
        raise EnvironmentTraceError(
            f"Run {run.run_id!r} has no environment snapshot"
        )

    # An empty configuration is allowed by the scenario schema.
    # Preserve it as empty rather than inventing defaults.
    return EnvironmentSnapshot(
        run_id=run.run_id,
        scenario_id=run.scenario_id,
        target_template=run.target_template,
        settings=MappingProxyType(dict(run.environment_config)),
    )


def _get_run(
    conn: psycopg.Connection,
    run_id: str,
) -> RunDetail:
    """Retrieve and validate the exact requested run."""
    if not isinstance(run_id, str) or not run_id.strip():
        raise EnvironmentTraceError("A run ID is required")

    run = get_run_detail(conn, run_id)

    if run is None:
        raise EnvironmentTraceNotFound(
            f"Run {run_id!r} was not found"
        )

    if run.run_id != run_id:
        raise EnvironmentTraceError(
            "The database returned a different run"
        )

    return run


def get_environment_snapshot(
    conn: psycopg.Connection,
    run_id: str,
) -> EnvironmentSnapshot:
    """Retrieve the saved configuration for exactly one run."""
    return snapshot_from_run(_get_run(conn, run_id))


def trace_test_from_run(
    run: RunDetail,
    test_case_id: str,
    *,
    expected_run_id: str | None = None,
) -> TestEnvironmentTrace:
    """Link a test result to the environment of its own run."""
    if (
        expected_run_id is not None
        and run.run_id != expected_run_id
    ):
        raise EnvironmentTraceError(
            "Test cannot use another run's environment"
        )

    if not isinstance(test_case_id, str) or not test_case_id.strip():
        raise EnvironmentTraceError(
            "A test-case ID is required"
        )

    matches = [
        test
        for test in run.test_cases
        if test.test_case_id == test_case_id
    ]

    if not matches:
        raise EnvironmentTraceNotFound(
            f"Test {test_case_id!r} does not belong "
            f"to run {run.run_id!r}"
        )

    if len(matches) != 1:
        raise EnvironmentTraceError(
            f"Duplicate test-case ID {test_case_id!r} "
            f"in run {run.run_id!r}"
        )

    test = matches[0]

    return TestEnvironmentTrace(
        run_id=run.run_id,
        test_case_id=test.test_case_id,
        result=test.result,
        expected_outcome=test.expected_outcome,
        actual_outcome=test.actual_outcome,
        environment=snapshot_from_run(run),
    )


def trace_test(
    conn: psycopg.Connection,
    run_id: str,
    test_case_id: str,
) -> TestEnvironmentTrace:
    """Trace one test through its run ID to the right environment."""
    return trace_test_from_run(
        _get_run(conn, run_id),
        test_case_id,
        expected_run_id=run_id,
    )


def trace_failed_tests(
    conn: psycopg.Connection,
    run_id: str,
) -> list[TestEnvironmentTrace]:
    """Find failed and errored tests with their environment settings."""
    run = _get_run(conn, run_id)

    return [
        trace_test_from_run(
            run,
            test.test_case_id,
            expected_run_id=run_id,
        )
        for test in run.test_cases
        if test.result in (
            TestCaseOutcome.FAIL,
            TestCaseOutcome.ERROR,
        )
    ]

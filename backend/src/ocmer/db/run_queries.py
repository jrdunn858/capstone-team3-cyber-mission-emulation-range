"""Read run records for the dashboard API (5.2.1, 5.3.1, 5.3.2).

Creating a run, moving it through its statuses and recording its results are in ocmer.db.runs; this
module only reads. Each query names its columns after the API's fields, so a row becomes the response
model as it is.
"""

import json
from datetime import UTC, datetime
from typing import Any

import psycopg
from psycopg.rows import dict_row

from ocmer.api.schemas.runs import RunDetail, RunSummary

# A RunSummary's fields, shared by the list and the detail so the two always agree. The scenario name
# and template are the ones the run started with, not the plan's current ones.
#
# The duration is worked out in the database, so the API server's clock can't disagree with the
# start time the database stamped. A run with an end time is measured to it, a running run is
# measured to now, and a run that never started has none.
_SUMMARY_COLUMNS = """
    e.run_key AS run_id, p.scenario_key AS scenario_id, e.scenario_title_snapshot AS scenario_name,
    e.template_key_snapshot AS target_template, e.status, e.started_at, e.completed_at AS ended_at,
    CASE
        WHEN e.started_at IS NULL THEN NULL
        WHEN e.completed_at IS NOT NULL THEN EXTRACT(EPOCH FROM e.completed_at - e.started_at)
        WHEN e.status = 'running' THEN EXTRACT(EPOCH FROM clock_timestamp() - e.started_at)
    END::float8 AS duration_seconds
"""

# Newest first by when the run record was created, so a pending run (which has no start time yet)
# is at the top instead of the bottom. Runs created in one transaction share a created_at, so the
# run ID breaks ties the same way every time.
_LIST_RUNS = f"""
SELECT {_SUMMARY_COLUMNS}
FROM ocmer.scenario_executions e
JOIN ocmer.test_plans p ON p.plan_id = e.plan_id
ORDER BY e.created_at DESC, e.run_key DESC
"""

# The test cases are gathered into a list by the same statement that reads the run, so both come
# from one snapshot of the database: a run that finishes while it is being read can't show as
# passed with its test cases still pending. They're in scenario order; a run without any gets [].
_GET_RUN = f"""
SELECT {_SUMMARY_COLUMNS},
       e.environment_settings_snapshot AS environment_config,
       e.peak_cpu_percent::float8 AS peak_cpu_percent, e.peak_memory_mb::float8 AS peak_memory_mb,
       e.cleanup_status, e.cleanup_error, e.killed_by, e.killed_at, e.kill_reason, e.error_reason,
       COALESCE(
           (SELECT json_agg(
                       json_build_object(
                           'test_case_id', r.test_case_key, 'action', r.action,
                           'expected_outcome', r.expected_outcome, 'actual_outcome', r.actual_outcome,
                           'result', r.result, 'duration_seconds', r.duration_seconds::float8,
                           'steps', r.step_results
                       )
                       ORDER BY r.execution_order
                   )
            FROM ocmer.execution_test_results r
            WHERE r.execution_id = e.execution_id),
           '[]'
       ) AS test_cases
FROM ocmer.scenario_executions e
JOIN ocmer.test_plans p ON p.plan_id = e.plan_id
WHERE e.run_key = %s
"""


def _in_utc(row: dict[str, Any]) -> dict[str, Any]:
    """The row with its times in UTC; the database returns them in its session's time zone."""
    return {name: value.astimezone(UTC) if isinstance(value, datetime) else value for name, value in row.items()}


def _as_text(settings: dict[str, Any]) -> dict[str, str]:
    """The settings with every value as text, since environment_config is a string-to-string map.

    Scenario files only have text values, but a number or true/false written straight to the run
    record would otherwise make the response invalid.
    """
    return {name: value if isinstance(value, str) else json.dumps(value) for name, value in settings.items()}


def list_run_summaries(conn: psycopg.Connection) -> list[RunSummary]:
    """Every run, newest first. Empty when no runs exist."""
    with conn.cursor(row_factory=dict_row) as cursor:
        return [RunSummary.model_validate(_in_utc(row)) for row in cursor.execute(_LIST_RUNS)]


def get_run_detail(conn: psycopg.Connection, run_id: str) -> RunDetail | None:
    """One run with everything the run detail page shows, or None if no run has this ID."""
    with conn.cursor(row_factory=dict_row) as cursor:
        row = cursor.execute(_GET_RUN, (run_id,)).fetchone()
    if row is None:
        return None
    return RunDetail.model_validate({**_in_utc(row), "environment_config": _as_text(row["environment_config"])})


def get_run_statuses(conn: psycopg.Connection, run_ids: list[str]) -> dict[str, str]:
    """The status of each of these run IDs that has a run record, in one query."""
    rows = conn.execute(
        "SELECT run_key, status FROM ocmer.scenario_executions WHERE run_key = ANY(%s)", (run_ids,)
    ).fetchall()
    return dict(rows)


def run_exists(conn: psycopg.Connection, run_id: str) -> bool:
    """Whether a run has this ID."""
    row = conn.execute("SELECT 1 FROM ocmer.scenario_executions WHERE run_key = %s", (run_id,)).fetchone()
    return row is not None

"""Read run records for the dashboard API (5.2.1).

Creating, starting and finishing a run are in ocmer.db.runs; this module only reads.
"""

from datetime import UTC, datetime

import psycopg

from ocmer.api.schemas.runs import RunSummary

# Newest first by when the run record was created, so a pending run (which has no start time yet)
# is at the top instead of the bottom. Runs created in one transaction share a created_at, so the
# run ID breaks ties the same way every time.
#
# The duration is worked out in the database, so the API server's clock can't disagree with the
# start time the database stamped. A run with an end time is measured to it, a running run is
# measured to now, and a run that never started has none.
_LIST_RUNS = """
SELECT e.run_key, p.scenario_key, e.scenario_title_snapshot, e.template_key_snapshot, e.status,
       e.started_at, e.completed_at,
       CASE
           WHEN e.started_at IS NULL THEN NULL
           WHEN e.completed_at IS NOT NULL THEN EXTRACT(EPOCH FROM e.completed_at - e.started_at)
           WHEN e.status = 'running' THEN EXTRACT(EPOCH FROM clock_timestamp() - e.started_at)
       END::float8
FROM ocmer.scenario_executions e
JOIN ocmer.test_plans p ON p.plan_id = e.plan_id
ORDER BY e.created_at DESC, e.run_key DESC
"""


def _utc(moment: datetime | None) -> datetime | None:
    """The same moment in UTC. The database returns times in its session's time zone, but the API's are UTC."""
    return moment.astimezone(UTC) if moment is not None else None


def list_run_summaries(conn: psycopg.Connection) -> list[RunSummary]:
    """Every run, newest first. Empty when no runs exist."""
    return [
        RunSummary(
            run_id=run_key,
            scenario_id=scenario_key,
            # The name the run started with, not the plan's current title.
            scenario_name=scenario_name,
            target_template=template_key,
            status=status,
            started_at=_utc(started_at),
            ended_at=_utc(completed_at),
            duration_seconds=duration_seconds,
        )
        for run_key, scenario_key, scenario_name, template_key, status, started_at, completed_at, duration_seconds
        in conn.execute(_LIST_RUNS)
    ]

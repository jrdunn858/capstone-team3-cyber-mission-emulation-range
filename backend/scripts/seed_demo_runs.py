"""Add sample runs to the database, one in each status, for trying the dashboard (tasks 5.2.1, 5.3.1).

Usage, from the ``backend/`` directory:

    uv run python scripts/seed_demo_runs.py

or, with the backend running in Docker (see the README):

    docker exec ocmer-backend docker-entrypoint.sh python /repo/backend/scripts/seed_demo_runs.py

The sample runs are named ``run-demo-0001`` and so on. Running the script again replaces them and
leaves every other run alone. Each has test case results, peak CPU and memory, and a cleanup result
to match its status, saved with the same functions the Testing Center uses (ocmer.db.runs). They have
no attacker events yet.
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path

import psycopg

from ocmer.api.schemas.scenarios import Scenario
from ocmer.config import settings
from ocmer.db.runs import (
    create_run,
    finish_run,
    mark_run_started,
    record_cleanup,
    record_metrics,
    record_test_result,
)
from ocmer.db.scenarios import save_scenario
from ocmer.db.setup import prepare_database, with_timeout

SCENARIOS = {
    "scn-demo-a": "Scenario A",
    "scn-demo-b": "Scenario B",
    "scn-demo-c": "Scenario C",
}


@dataclass(frozen=True)
class DemoRun:
    number: str
    scenario_id: str
    status: str
    minutes_ago: int  # when the run was created
    seconds: int | None  # how long it ran for
    # Test case ID -> (result, what was observed, seconds it took). The example scenario has tc-01
    # and tc-02; one left out stays pending, or becomes not_run when the run finishes.
    results: dict[str, tuple[str, str, float]] = field(default_factory=dict)
    peaks: tuple[float, float] | None = None  # peak CPU percent and memory MB
    cleanup: tuple[str, str | None] | None = None  # cleanup status, and what was left behind


SETTING_ENABLED = ("pass", "The setting is enabled.", 1.4)
PORT_OPEN = ("pass", "Port 22 accepted a connection.", 0.8)
VERIFIED = ("verified", None)

DEMO_RUNS = [
    DemoRun(
        "0001", "scn-demo-a", "passed", minutes_ago=300, seconds=180,
        results={"tc-01": SETTING_ENABLED, "tc-02": PORT_OPEN}, peaks=(38.5, 412.0), cleanup=VERIFIED,
    ),
    DemoRun(
        "0002", "scn-demo-a", "failed", minutes_ago=240, seconds=200,
        results={"tc-01": SETTING_ENABLED, "tc-02": ("fail", "Connection refused on port 22.", 30.2)},
        peaks=(41.0, 430.5), cleanup=VERIFIED,
    ),
    # No measurements, so the dashboard shows "Not recorded", and a cleanup that left something behind.
    DemoRun(
        "0003", "scn-demo-c", "error", minutes_ago=180, seconds=12,
        results={"tc-01": ("error", "The target did not respond.", 10.0)},
        cleanup=("failed", "Network ocmer-run-demo-0003-network was still present after teardown."),
    ),
    # Over 100% CPU means more than one core, and over 1024 MB shows as GB.
    DemoRun(
        "0004", "scn-demo-b", "killed", minutes_ago=120, seconds=150,
        results={"tc-01": SETTING_ENABLED}, peaks=(122.0, 1536.0), cleanup=VERIFIED,
    ),
    DemoRun(
        "0005", "scn-demo-b", "running", minutes_ago=4, seconds=95,
        results={"tc-01": SETTING_ENABLED}, peaks=(64.0, 298.0),
    ),
    DemoRun("0006", "scn-demo-a", "pending", minutes_ago=1, seconds=None),
]


def save_demo_scenarios(conn: psycopg.Connection) -> dict[str, str]:
    """Save the demo scenarios (copies of the example scenario) and return their plan IDs."""
    example = json.loads((Path(settings.data_dir) / "scenario.example.json").read_text(encoding="utf-8"))
    plan_ids = {}
    for scenario_id, name in SCENARIOS.items():
        row = conn.execute("SELECT plan_id FROM ocmer.test_plans WHERE scenario_key = %s", (scenario_id,)).fetchone()
        if row is None:
            scenario = Scenario.model_validate({**example, "scenario_id": scenario_id, "scenario_name": name})
            plan_ids[scenario_id] = save_scenario(conn, scenario)
        else:
            plan_ids[scenario_id] = str(row[0])
    return plan_ids


def add_demo_run(conn, plan_id, run, now):
    """Create one run, record what it did, move it to its status, then set its times to match."""
    run_key = f"run-demo-{run.number}"
    status, minutes_ago, seconds = run.status, run.minutes_ago, run.seconds
    create_run(conn, plan_id, run_key=run_key)
    if status != "pending":
        mark_run_started(conn, run_key)
    for test_case_id, (result, observed, took) in run.results.items():
        record_test_result(conn, run_key, test_case_id, result, actual_outcome=observed, duration_seconds=took)
    if run.peaks is not None:
        record_metrics(conn, run_key, peak_cpu_percent=run.peaks[0], peak_memory_mb=run.peaks[1])
    if status == "killed":
        finish_run(conn, run_key, "killed", killed_by="operator", kill_reason="Stopped during a demo")
    elif status in ("passed", "failed", "error"):
        finish_run(conn, run_key, status)
    if run.cleanup is not None:
        record_cleanup(conn, run_key, *run.cleanup)

    created = now - timedelta(minutes=minutes_ago)
    if status == "pending":
        conn.execute("UPDATE ocmer.scenario_executions SET created_at = %s WHERE run_key = %s", (created, run_key))
    elif status == "running":
        started = now - timedelta(seconds=seconds)
        conn.execute(
            "UPDATE ocmer.scenario_executions SET created_at = %s, started_at = %s WHERE run_key = %s",
            (created, started, run_key),
        )
    else:
        started = created + timedelta(seconds=5)
        ended = started + timedelta(seconds=seconds)
        conn.execute(
            "UPDATE ocmer.scenario_executions SET created_at = %s, started_at = %s, completed_at = %s,"
            " killed_at = CASE WHEN killed_at IS NULL THEN NULL ELSE %s END WHERE run_key = %s",
            (created, started, ended, ended, run_key),
        )


def main() -> int:
    try:
        prepare_database(settings.database_url)
        with psycopg.connect(with_timeout(settings.database_url)) as conn:
            conn.execute("DELETE FROM ocmer.scenario_executions WHERE run_key LIKE 'run-demo-%'")
            plan_ids = save_demo_scenarios(conn)
            # The database's clock, which the API measures running runs with.
            now = conn.execute("SELECT now()").fetchone()[0]
            for run in DEMO_RUNS:
                add_demo_run(conn, plan_ids[run.scenario_id], run, now)
    except psycopg.OperationalError as exc:
        print(f"error: could not reach PostgreSQL: {exc}", file=sys.stderr)
        return 1
    for run in DEMO_RUNS:
        print(f"run-demo-{run.number}  {run.status:8}  {SCENARIOS[run.scenario_id]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

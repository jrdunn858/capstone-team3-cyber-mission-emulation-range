"""Add sample runs and a draft scenario for trying the dashboard (tasks 5.2.1, 5.3.1, 5.3.2, 5.5.1).

Usage, from the ``backend/`` directory:

    uv run python scripts/seed_demo_runs.py

or, with the backend running in Docker (see the README):

    docker exec ocmer-backend docker-entrypoint.sh python /repo/backend/scripts/seed_demo_runs.py

The sample runs are named ``run-demo-0001`` and so on. Running the script again replaces them and
leaves every other run alone. Each has test case results, peak CPU and memory, and a cleanup result
to match its status, saved with the same functions the Testing Center uses (ocmer.db.runs). Each run
that started also has attacker events, in its event log ``data/runs/<run_id>/events.jsonl``
(ocmer.services.event_log).

It also saves ``scn-demo-draft`` as an AI draft waiting for approval, to try approving or rejecting
on its Review page in the dashboard (5.5.3) or at /docs. Running the script again puts it back to
waiting.
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path

import psycopg

from ocmer.api.schemas.runs import AttackerEvent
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
from ocmer.services.event_log import event_log_path

SCENARIOS = {
    "scn-demo-a": "Scenario A",
    "scn-demo-b": "Scenario B",
    "scn-demo-c": "Scenario C",
}

# Saved the way the AI planner handoff (2.5.2) saves a draft, so it can't run until it's approved.
DRAFT_SCENARIO_ID = "scn-demo-draft"
DRAFT_SCENARIO_NAME = "Scenario D"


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
    error_reason: str | None = None  # why an error run couldn't be carried out (5.14.1)
    # Attacker events: (seconds after the run started, test case ID or None, action, detail or None).
    events: tuple[tuple[int, str | None, str, str | None], ...] = ()


SETTING_ENABLED = ("pass", "The setting is enabled.", 1.4)
PORT_OPEN = ("pass", "Port 22 accepted a connection.", 0.8)
VERIFIED = ("verified", None)

# Action names from the attacker execution code (4.3.1).
JOINED_NETWORK = (2, None, "network_connection", "Connected to the run's network.")
READ_SETTING = (6, "tc-01", "file_read", "Read /etc/ssh/sshd_config.")

DEMO_RUNS = [
    DemoRun(
        "0001", "scn-demo-a", "passed", minutes_ago=300, seconds=180,
        results={"tc-01": SETTING_ENABLED, "tc-02": PORT_OPEN}, peaks=(38.5, 412.0), cleanup=VERIFIED,
        events=(JOINED_NETWORK, READ_SETTING, (40, "tc-02", "network_connection", "Connected on port 22.")),
    ),
    DemoRun(
        "0002", "scn-demo-a", "failed", minutes_ago=240, seconds=200,
        results={"tc-01": SETTING_ENABLED, "tc-02": ("fail", "Connection refused on port 22.", 30.2)},
        peaks=(41.0, 430.5), cleanup=VERIFIED,
        # The retry has no detail, so the dashboard shows that column empty.
        events=(
            JOINED_NETWORK,
            READ_SETTING,
            (35, "tc-02", "network_connection", "Port 22 refused the connection."),
            (66, "tc-02", "network_connection", None),
        ),
    ),
    # No measurements, so the dashboard shows "Not recorded", and a cleanup that left something behind.
    DemoRun(
        "0003", "scn-demo-c", "error", minutes_ago=180, seconds=12,
        results={"tc-01": ("error", "The target did not respond.", 10.0)},
        cleanup=("failed", "Network ocmer-run-demo-0003-network was still present after teardown."),
        error_reason="The run stopped before it could finish (TimeoutError): the target did not respond",
        events=(JOINED_NETWORK,),
    ),
    # Over 100% CPU means more than one core, and over 1024 MB shows as GB.
    DemoRun(
        "0004", "scn-demo-b", "killed", minutes_ago=120, seconds=150,
        results={"tc-01": SETTING_ENABLED}, peaks=(122.0, 1536.0), cleanup=VERIFIED,
        events=(JOINED_NETWORK, READ_SETTING, (30, None, "command_execution", "Ran a command on the target.")),
    ),
    DemoRun(
        "0005", "scn-demo-b", "running", minutes_ago=4, seconds=95,
        results={"tc-01": SETTING_ENABLED}, peaks=(64.0, 298.0),
        events=(JOINED_NETWORK, READ_SETTING, (60, "tc-02", "network_connection", "Connecting on port 22.")),
    ),
    DemoRun("0006", "scn-demo-a", "pending", minutes_ago=1, seconds=None),
]


def save_demo_scenarios(conn: psycopg.Connection) -> dict[str, str]:
    """Save the demo scenarios (copies of the example scenario) and return their plan IDs.

    The draft is saved waiting for approval, or put back to waiting if it was already decided.
    """
    example = json.loads((Path(settings.data_dir) / "scenario.example.json").read_text(encoding="utf-8"))
    plan_ids = {}
    for scenario_id, name in SCENARIOS.items():
        row = conn.execute("SELECT plan_id FROM ocmer.test_plans WHERE scenario_key = %s", (scenario_id,)).fetchone()
        if row is None:
            scenario = Scenario.model_validate({**example, "scenario_id": scenario_id, "scenario_name": name})
            plan_ids[scenario_id] = save_scenario(conn, scenario)
        else:
            plan_ids[scenario_id] = str(row[0])

    reset = conn.execute(
        "UPDATE ocmer.test_plans SET approval_status = 'pending_approval', approval_decided_by = NULL,"
        " approval_decided_at = NULL, approval_reason = NULL WHERE scenario_key = %s",
        (DRAFT_SCENARIO_ID,),
    )
    if reset.rowcount == 0:
        draft = {**example, "scenario_id": DRAFT_SCENARIO_ID, "scenario_name": DRAFT_SCENARIO_NAME}
        save_scenario(conn, Scenario.model_validate(draft), approval_status="pending_approval")
    return plan_ids


def demo_times(run, now):
    """When the run was created, started and ended, to match its status."""
    created = now - timedelta(minutes=run.minutes_ago)
    if run.status == "pending":
        return created, None, None
    if run.status == "running":
        return created, now - timedelta(seconds=run.seconds), None
    started = created + timedelta(seconds=5)
    return created, started, started + timedelta(seconds=run.seconds)


def add_demo_run(conn, plan_id, run, now):
    """Create one run, record what it did, move it to its status, then set its times to match."""
    run_key = f"run-demo-{run.number}"
    status = run.status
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
        finish_run(conn, run_key, status, error_reason=run.error_reason)
    if run.cleanup is not None:
        record_cleanup(conn, run_key, *run.cleanup)

    created, started, ended = demo_times(run, now)
    conn.execute(
        "UPDATE ocmer.scenario_executions SET created_at = %s, started_at = %s, completed_at = %s,"
        " killed_at = CASE WHEN killed_at IS NULL THEN NULL ELSE %s::timestamptz END WHERE run_key = %s",
        (created, started, ended, ended, run_key),
    )


def write_demo_events(run, now):
    """Write the run's event log in the format the API reads, replacing any from before."""
    run_key = f"run-demo-{run.number}"
    path = event_log_path(run_key)
    path.unlink(missing_ok=True)
    if not run.events:
        return
    _, started, _ = demo_times(run, now)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as log:
        for after, test_case_id, action, detail in run.events:
            event = AttackerEvent(
                timestamp=started + timedelta(seconds=after),
                run_id=run_key,
                test_case_id=test_case_id,
                action=action,
                detail=detail,
            )
            log.write(event.model_dump_json() + "\n")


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
        write_demo_events(run, now)
        events = f"{len(run.events)} attacker event(s)"
        print(f"run-demo-{run.number}  {run.status:8}  {SCENARIOS[run.scenario_id]}, {events}")
    print(
        f"{DRAFT_SCENARIO_ID}  waiting for approval  {DRAFT_SCENARIO_NAME}, "
        "approve or reject it on its Review page in the dashboard"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())

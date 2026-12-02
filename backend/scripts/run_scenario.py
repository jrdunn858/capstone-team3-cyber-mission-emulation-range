"""Build a test plan from an approved scenario and hand it to the lifecycle interface (task 2.3.3).

Uses ocmer.db.runs.run_scenario (building on tasks 2.4.4, 5.5.1, and the Epic 1
range lifecycle interface from 1.2.1) to create a pending run record for an
approved scenario and pass its test plan to the lifecycle interface. When a
scenario is waiting for approval or rejected, create_run raises PlanNotApproved,
nothing is saved or provisioned, and the command exits with status code 1.

With --pipeline the command doesn't stop at the hand-off: it carries the run through
the run pipeline (5.14.1, ocmer.services.run_pipeline), which starts the environment,
finishes the run, tears the environment down and records the cleanup check. It then
prints the finished run as GET /api/runs/{run_id} returns it. It exits with status code
0 when the run was carried out (passed or failed) and nothing was left behind, and 1
when the run ended as error or killed, or its cleanup failed.

Usage, from the backend/ directory:

    uv run python scripts/run_scenario.py scn-ssh-password-auth-check
    uv run python scripts/run_scenario.py scn-ssh-password-auth-check --run-key run-20261030-141530-123456 --start
    uv run python scripts/run_scenario.py scn-ssh-password-auth-check --pipeline
    uv run python scripts/run_scenario.py scn-ssh-password-auth-check --profile lab --pipeline
    uv run python scripts/run_scenario.py scn-ssh-password-auth-check --target linux-basic --pipeline

--profile, --replicas and --target (a target template, 1.8.1) run the scenario with another
configuration than its own, which the run records.
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

import psycopg

from ocmer.config import settings
from ocmer.api.schemas.runs import RunDetail
from ocmer.db.approvals import PlanNotFound
from ocmer.db.run_queries import get_run_detail
from ocmer.db.runs import PlanNotApproved, RunNotFound, run_scenario
from ocmer.db.setup import prepare_database, with_timeout
from ocmer.services.range_lifecycle import RangeError, RangeLifecycle
from ocmer.services.run_keys import is_valid_run_key
from ocmer.services.run_pipeline import run_saved_scenario


def main(
    argv: list[str] | None = None,
    *,
    conn: psycopg.Connection | None = None,
    lifecycle: RangeLifecycle | None = None,
) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Build a test plan from an approved OCMER scenario, create its run record, "
            "and hand the test plan to the Epic 1 environment lifecycle interface."
        ),
    )
    parser.add_argument(
        "scenario",
        help="saved scenario ID or name to run",
    )
    parser.add_argument(
        "--run-key",
        help="run key to provision under (default: generate run-<timestamp>)",
    )
    parser.add_argument(
        "--profile",
        help="target profile override (default: scenario environment_config.profile or baseline)",
    )
    parser.add_argument(
        "--replicas",
        type=int,
        help="number of target containers (default: scenario environment_config.replicas or 1)",
    )
    parser.add_argument(
        "--target",
        dest="target_template",
        help="target template to build the environment as, such as linux-ssh (default: the scenario's)",
    )
    parser.add_argument(
        "--start",
        action="store_true",
        help="also start the environment after creating it (default: created, not started)",
    )
    parser.add_argument(
        "--pipeline",
        action="store_true",
        help=(
            "carry the run through the whole run pipeline: start the environment, finish the run, "
            "tear the environment down and record the cleanup check, then print the finished run "
            "(default: stop once the environment is created)"
        ),
    )
    args = parser.parse_args(argv)

    if args.run_key is not None and not is_valid_run_key(args.run_key):
        print(
            f"error: run key must start with 'run-' to name a run's environment (got {args.run_key!r})",
            file=sys.stderr,
        )
        return 1

    try:
        if args.pipeline:
            finished_run = _run_through_pipeline(args, conn, lifecycle)
        elif conn is not None:
            test_plan, environment = run_scenario(
                conn,
                args.scenario,
                lifecycle=lifecycle,
                run_key=args.run_key,
                profile=args.profile,
                replicas=args.replicas,
                start=args.start,
                target_template=args.target_template,
            )
        else:
            prepare_database(settings.database_url)
            with psycopg.connect(with_timeout(settings.database_url)) as db_conn:
                test_plan, environment = run_scenario(
                    db_conn,
                    args.scenario,
                    lifecycle=lifecycle,
                    run_key=args.run_key,
                    profile=args.profile,
                    replicas=args.replicas,
                    start=args.start,
                    target_template=args.target_template,
                )
    except psycopg.OperationalError as exc:
        print(f"error: could not reach PostgreSQL: {exc}", file=sys.stderr)
        return 1
    except (PlanNotApproved, PlanNotFound, RunNotFound, RangeError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    if args.pipeline:
        return _report_finished_run(finished_run)

    output: dict[str, Any] = {
        "run_key": test_plan.run_key,
        "execution_id": test_plan.execution_id,
        "plan_id": test_plan.plan_id,
        "status": test_plan.status,
        "scenario_id": test_plan.scenario.scenario_id,
        "scenario_name": test_plan.scenario.scenario_name,
        "target_template": test_plan.target_template,
        "profile": test_plan.profile,
        "replicas": test_plan.replicas,
        "test_cases": [case.model_dump() for case in test_plan.scenario.test_cases],
        "environment": environment,
        "message": (
            f"Run '{test_plan.run_key}' created for approved scenario "
            f"'{test_plan.scenario.scenario_id}' and handed to the lifecycle interface."
        ),
    }
    print(json.dumps(output, indent=2))
    return 0


def _run_through_pipeline(
    args: argparse.Namespace,
    conn: psycopg.Connection | None,
    lifecycle: RangeLifecycle | None,
) -> RunDetail:
    """Create the run and carry it through the run pipeline (5.14.1). Returns the run as it ended."""

    def run(db_conn: psycopg.Connection) -> RunDetail:
        test_plan = run_saved_scenario(
            db_conn,
            args.scenario,
            lifecycle=lifecycle,  # type: ignore[arg-type]
            run_key=args.run_key,
            profile=args.profile,
            replicas=args.replicas,
            target_template=args.target_template,
        )
        finished_run = get_run_detail(db_conn, test_plan.run_key)
        assert finished_run is not None  # the pipeline has just finished it
        return finished_run

    if conn is not None:
        return run(conn)
    prepare_database(settings.database_url)
    with psycopg.connect(with_timeout(settings.database_url)) as db_conn:
        return run(db_conn)


def _report_finished_run(run: RunDetail) -> int:
    """Print a run the pipeline has finished, and return the command's status code.

    0 when the run was carried out (passed or failed) and its cleanup is verified. 1 when it ended
    as error or killed, or something was left behind, with the reason on stderr.
    """
    carried_out = run.status in ("passed", "failed")
    cleaned_up = run.cleanup_status == "verified"
    cleanup = run.cleanup_status.value if run.cleanup_status else "not recorded"
    output: dict[str, Any] = {
        **run.model_dump(mode="json"),
        "message": f"Run '{run.run_id}' for scenario '{run.scenario_id}' ended as {run.status.value}; cleanup {cleanup}.",
    }
    print(json.dumps(output, indent=2))

    if run.status == "error":
        print(f"error: run {run.run_id} ended as error: {run.error_reason or 'no reason recorded'}", file=sys.stderr)
    elif run.killed_by:
        print(f"error: run {run.run_id} was killed by {run.killed_by}: {run.kill_reason}", file=sys.stderr)
    elif not carried_out:
        print(f"error: run {run.run_id} was left {run.status.value}", file=sys.stderr)
    if not cleaned_up:
        print(f"error: cleanup of run {run.run_id} is {cleanup}: {run.cleanup_error or 'no result'}", file=sys.stderr)
    return 0 if carried_out and cleaned_up else 1


if __name__ == "__main__":
    sys.exit(main())

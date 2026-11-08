"""Build a test plan from an approved scenario and hand it to the lifecycle interface (task 2.3.3).

Uses ocmer.db.runs.run_scenario (building on tasks 2.4.4, 5.5.1, and the Epic 1
range lifecycle interface from 1.2.1) to create a pending run record for an
approved scenario and pass its test plan to the lifecycle interface. When a
scenario is waiting for approval or rejected, create_run raises PlanNotApproved,
nothing is saved or provisioned, and the command exits with status code 1.

Usage, from the backend/ directory:

    uv run python scripts/run_scenario.py scn-ssh-password-auth-check
    uv run python scripts/run_scenario.py scn-ssh-password-auth-check --run-key run-20261030-141530-123456 --start
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

import psycopg

from ocmer.config import settings
from ocmer.db.approvals import PlanNotFound
from ocmer.db.runs import PlanNotApproved, RunNotFound, run_scenario
from ocmer.db.setup import prepare_database, with_timeout
from ocmer.services.range_lifecycle import RangeError, RangeLifecycle
from ocmer.services.run_keys import is_valid_run_key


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
        "--start",
        action="store_true",
        help="also start the environment after creating it (default: created, not started)",
    )
    args = parser.parse_args(argv)

    if args.run_key is not None and not is_valid_run_key(args.run_key):
        print(
            f"error: run key must start with 'run-' to name a run's environment (got {args.run_key!r})",
            file=sys.stderr,
        )
        return 1

    try:
        if conn is not None:
            test_plan, environment = run_scenario(
                conn,
                args.scenario,
                lifecycle=lifecycle,
                run_key=args.run_key,
                profile=args.profile,
                replicas=args.replicas,
                start=args.start,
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
                )
    except psycopg.OperationalError as exc:
        print(f"error: could not reach PostgreSQL: {exc}", file=sys.stderr)
        return 1
    except (PlanNotApproved, PlanNotFound, RunNotFound, RangeError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    output: dict[str, Any] = {
        "run_key": test_plan.run_key,
        "execution_id": test_plan.execution_id,
        "plan_id": test_plan.plan_id,
        "status": test_plan.status,
        "scenario_id": test_plan.scenario.scenario_id,
        "scenario_name": test_plan.scenario.scenario_name,
        "target_template": test_plan.scenario.target_template,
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


if __name__ == "__main__":
    sys.exit(main())

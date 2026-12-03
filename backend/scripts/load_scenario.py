"""Load and validate an OCMER scenario file from the CLI (task 2.3.1).

Uses the shared scenario validator (ocmer.services.scenario_validation)
from task 2.2.1. When given a valid scenario file, confirms that the scenario
is loaded (and, when --save is passed, saves it to PostgreSQL, updating it if
it is already saved).
When given an invalid or unreadable file, prints the validation error to
stderr and exits with a non-zero status code.

Usage, from the backend/ directory:

    uv run python scripts/load_scenario.py ../data/examples/valid/ssh-password-auth.json
    uv run python scripts/load_scenario.py ../data/examples/valid/ssh-password-auth.json --save
    uv run python scripts/load_scenario.py - < ../data/examples/valid/ssh-password-auth.json

Save the SSH example from data/examples/valid/, as above. data/scenario.example.json
has the same scenario ID but is an older linux-basic copy with no steps, kept as the
tests' fixture, so saving it replaces the runnable linux-ssh scenario.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import psycopg

from ocmer.api.schemas.scenarios import Scenario
from ocmer.config import settings
from ocmer.db.approvals import PlanAlreadyDecided
from ocmer.db.scenarios import (
    ScenarioAlreadyExists,
    UnknownTargetTemplate,
    save_scenario,
)
from ocmer.db.setup import prepare_database, with_timeout
from ocmer.services.scenario_validation import (
    ScenarioValidationError,
    load_scenario_file,
    validate_scenario,
)


def _persist_scenario(conn: psycopg.Connection, scenario: Scenario) -> str:
    """Save the validated scenario in PostgreSQL, updating it if it is already saved."""
    return save_scenario(conn, scenario, update_existing=True)


def main(argv: list[str] | None = None, *, conn: psycopg.Connection | None = None,) -> int:
    parser = argparse.ArgumentParser(
        description="Load and validate an OCMER scenario JSON file.",
    )

    parser.add_argument(
        "scenario_file",
        help="path to a scenario JSON file, or '-' to read JSON from stdin",
    )

    parser.add_argument(
        "--save",
        action="store_true",
        help="also save the validated scenario into the PostgreSQL database, updating it if it is already saved",
    )

    args = parser.parse_args(argv)

    # Try to load the scenario provided in stdin
    try:
        if args.scenario_file == "-":
            scenario = validate_scenario(sys.stdin.read())
        else:
            scenario = load_scenario_file(Path(args.scenario_file))

    except ScenarioValidationError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    # Save the scenario, updating it if it is already saved
    plan_id: str | None = None
    if conn is not None:
        try:
            plan_id = _persist_scenario(conn, scenario)
        except (UnknownTargetTemplate, ScenarioAlreadyExists, PlanAlreadyDecided) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1

    # Without a connection passed in, --save opens its own
    elif args.save:
        try:
            prepare_database(settings.database_url)
            with psycopg.connect(with_timeout(settings.database_url)) as db_conn:
                plan_id = _persist_scenario(db_conn, scenario)
        except psycopg.OperationalError as exc:
            print(f"error: could not reach PostgreSQL: {exc}", file=sys.stderr)
            return 1
        except (UnknownTargetTemplate, ScenarioAlreadyExists, PlanAlreadyDecided) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1

    output: dict[str, Any] = {
        "loaded": True,
        "valid": True,
        "status": "loaded",
        "scenario_id": scenario.scenario_id,
        "scenario_name": scenario.scenario_name,
        "target_template": scenario.target_template,
        "test_cases": [case.test_case_id for case in scenario.test_cases],
        "message": (
            f"Scenario '{scenario.scenario_id}' ({scenario.scenario_name}) "
            "loaded and validated successfully."
        ),
        "scenario": scenario.model_dump(exclude_none=True),
    }
    if plan_id is not None:
        output["saved"] = True
        output["plan_id"] = plan_id

    print(json.dumps(output, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())


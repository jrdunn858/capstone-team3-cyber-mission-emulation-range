"""Load and validate an OCMER scenario file from the CLI (task 2.3.1).

Uses the shared scenario validator (ocmer.services.scenario_validation)
from task 2.2.1. When given a valid scenario file, confirms that the scenario
is loaded (and optionally saves it to PostgreSQL when --save is passed).
When given an invalid or unreadable file, prints the validation error to
stderr and exits with a non-zero status code.

Usage, from the backend/ directory:

    uv run python scripts/load_scenario.py ../data/scenario.example.json
    uv run python scripts/load_scenario.py ../data/scenario.example.json --save
    uv run python scripts/load_scenario.py - < ../data/scenario.example.json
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
    """Save the validated scenario in PostgreSQL, or return its existing plan_id."""
    try:
        return save_scenario(conn, scenario)
    except ScenarioAlreadyExists:
        row = conn.execute(
            "SELECT plan_id FROM ocmer.test_plans WHERE scenario_key = %s",
            (scenario.scenario_id,),
        ).fetchone()
        if row is None:
            raise
        return str(row[0])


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
        help="also save the validated scenario into the PostgreSQL database",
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

    # Either save the new scenario or return the existing one
    plan_id: str | None = None
    if conn is not None:
        try:
            plan_id = _persist_scenario(conn, scenario)
        except (UnknownTargetTemplate, ScenarioAlreadyExists) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1

    # If the connection to the database is open, save the new/updated scenario to the database
    elif args.save:
        try:
            prepare_database(settings.database_url)
            with psycopg.connect(with_timeout(settings.database_url)) as db_conn:
                plan_id = _persist_scenario(db_conn, scenario)
        except psycopg.OperationalError as exc:
            print(f"error: could not reach PostgreSQL: {exc}", file=sys.stderr)
            return 1
        except (UnknownTargetTemplate, ScenarioAlreadyExists) as exc:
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


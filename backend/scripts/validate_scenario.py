"""Validate an OCMER scenario file from the CLI (tasks 2.2.1 and 2.3.1).

Uses the shared scenario validator (``ocmer.services.scenario_validation``)
that is also used by the AI planner (Epic 3) and the API (Epic 5).

Usage, from the ``backend/`` directory:

    uv run python scripts/validate_scenario.py ../data/scenario.example.json
    uv run python scripts/validate_scenario.py - < ../data/scenario.example.json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from ocmer.services.scenario_validation import (
    ScenarioValidationError,
    validate_scenario,
    validate_scenario_file,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Validate an OCMER scenario JSON file against the shared scenario schema.",
    )
    parser.add_argument(
        "scenario_file",
        help="path to a scenario JSON file, or '-' to read JSON from stdin",
    )
    args = parser.parse_args(argv)

    try:
        if args.scenario_file == "-":
            scenario = validate_scenario(sys.stdin.read())
        else:
            scenario = validate_scenario_file(Path(args.scenario_file))
    except ScenarioValidationError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    print(
        json.dumps(
            {
                "valid": True,
                "loaded": True,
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
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())


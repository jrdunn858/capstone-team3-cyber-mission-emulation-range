"""Generate and load an OCMER scenario file from the CLI (task 2.5.1)

Uses the existing scenario_generation.py library to create a scenario,
given that the AI planner is available, and return that generated
scenario to be used in load_scenario.py --save to add it to the working
area and database.
"""

import argparse
import asyncio
import json
import sys
from typing import Any

import psycopg
from fastapi import HTTPException
from pydantic import ValidationError

# AI generation/structure imports
from ocmer.api.routes.ollama import generate_scenario
from ocmer.api.schemas.ai_scenarios import ScenarioGenerateRequest, ScenarioGenerateResponse

# Imports for scenarios and DB interaction
from ocmer.api.schemas.scenarios import Scenario
from ocmer.config import settings
from ocmer.db.scenarios import ScenarioAlreadyExists, UnknownTargetTemplate, save_scenario
from ocmer.db.setup import prepare_database, with_timeout
from ocmer.db.approvals import PlanAlreadyDecided
from ocmer.services.scenario_validation import ScenarioValidationError, validate_candidate_scenario

def _persist_candidate(conn: psycopg.Connection, scenario: Scenario) -> str:
    """ Save the validated AI candidate scenario in the Postgresql database
            with `pending_approval` status
    """
    return save_scenario(
        conn,
        scenario,
        approval_status="pending_approval",
        update_existing=True,
    )

def query_ai_planner(goal: str) -> tuple[ScenarioGenerateResponse, Scenario]:
    """Send the goal to the Epic 3 AI planner and load the returned scenario"""
    request = ScenarioGenerateRequest(goal=goal)
    response = asyncio.run(generate_scenario(request))

    # Validate the generated scenario response
    scenario = validate_candidate_scenario(response.candidate)

    return response, scenario

def main(argv: list[str] | None = None, *, conn: psycopg.Connection | None = None) -> int:
    # Add args to the parser to read from the command line (descripton, goal, --save)
    parser = argparse.ArgumentParser(
        description="Send a short goal to the AI planner and load the returned candidate scenario.",
    )
    
    parser.add_argument(
        "goal",
        help="short goal for the AI planner, or '-' to read the goal from stdin",
    )
    
    parser.add_argument(
        "--save",
        action="store_true",
        help="also save the candidate scenario in PostgreSQL as pending_approval",
    )

    args = parser.parse_args(argv)

    # Read in goal from CLI args OR stdin
    # Ex: `echo "example" | uv run python scripts/generate_scenario.py -`
    raw_goal = sys.stdin.read() if args.goal == "-" else args.goal

    # Generate the scenario from the AI planner
    try:
        generated, scenario = query_ai_planner(raw_goal)

    # Goal validation error
    except ValidationError as exception:
        messages = "; ".join(err.get("msg", "Invalid goal") for err in exception.errors())
        print(f"error: {messages}", file=sys.stderr)
        return 1

    # HTTP request error
    except HTTPException as exception:
        detail = (
            exception.detail["detail"] if isinstance(exception.detail, dict) and "detail" in exception.detail
            else exception.detail
        )
        print(f"error: {detail}", file=sys.stderr)
        return 1

    # Scenario validation error
    except ScenarioValidationError as exception:
        print(f"error: {exception}", file=sys.stderr)
        return 1

    # Add the candidate to the database if specified
    plan_id: str | None = None
    if conn is not None:
        try:
            plan_id = _persist_candidate(conn, scenario)

        except (UnknownTargetTemplate, ScenarioAlreadyExists, PlanAlreadyDecided) as exception:
            print(f"error: {exception}", file=sys.stderr)
            return 1

    # If the database connection doesn't exist yet, create a connection
    elif args.save:
        try:
            prepare_database(settings.database_url)
            with psycopg.connect(with_timeout(settings.database_url)) as db_conn:
                plan_id = _persist_candidate(db_conn, scenario)

        # If it can't connect to the database, return an error
        except psycopg.OperationalError as exception:
            print(f"error: could not reach PostgreSQL: {exception}", file=sys.stderr)
            return 1

        except (UnknownTargetTemplate, ScenarioAlreadyExists, PlanAlreadyDecided) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1

    scenario_data = scenario.model_dump(exclude_none=True)
    output: dict[str, Any] = {
        "loaded": True,
        "valid": True,
        "status": "loaded",
        "goal": raw_goal.strip(),
        "model": generated.model,
        "template_id": generated.template_id,
        "scenario_id": scenario.scenario_id,
        "scenario_name": scenario.scenario_name,
        "target_template": scenario.target_template,
        "test_cases": [case.test_case_id for case in scenario.test_cases],
        "message": (
            f"Candidate scenario '{scenario.scenario_id}' ({scenario.scenario_name}) "
            "generated and loaded successfully."
        ),
        "candidate": scenario_data,
        "scenario": scenario_data,
    }
    if plan_id is not None:
        output["saved"] = True
        output["plan_id"] = plan_id
        output["approval_status"] = "pending_approval"

    print(json.dumps(output, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())

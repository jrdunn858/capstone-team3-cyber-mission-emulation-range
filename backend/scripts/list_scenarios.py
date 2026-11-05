"""List all saved OCMER scenarios from the database from the CLI (task 2.3.2).

Uses ocmer.db.scenarios.list_saved_scenarios (building on task 2.4.3) to query
PostgreSQL and output each saved scenario's name, target template and approval
status.

Usage, from the backend/ directory:

    uv run python scripts/list_scenarios.py
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

import psycopg

from ocmer.config import settings
from ocmer.db.scenarios import list_saved_scenarios
from ocmer.db.setup import prepare_database, with_timeout


def main(
    argv: list[str] | None = None,
    *,
    conn: psycopg.Connection | None = None,
) -> int:
    parser = argparse.ArgumentParser(
        description="List all saved OCMER scenarios from the PostgreSQL database.",
    )
    parser.parse_args(argv)

    if conn is not None:
        scenarios = list_saved_scenarios(conn)
    else:
        try:
            prepare_database(settings.database_url)
            with psycopg.connect(with_timeout(settings.database_url)) as db_conn:
                scenarios = list_saved_scenarios(db_conn)
        except psycopg.OperationalError as exc:
            print(f"error: could not reach PostgreSQL: {exc}", file=sys.stderr)
            return 1

    output: dict[str, Any] = {
        "scenarios": [scenario.model_dump(mode="json") for scenario in scenarios],
        "count": len(scenarios),
        "message": (
            f"{len(scenarios)} saved scenario(s) found."
            if scenarios
            else "No saved scenarios found."
        ),
    }

    print(json.dumps(output, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())


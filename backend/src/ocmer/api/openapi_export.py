"""Write the dashboard API's OpenAPI schema to docs/api/openapi.json for contract review.

The file covers only the dashboard endpoints (the /api/runs, /api/ranges and /api/scenarios routers),
so it changes only when the dashboard contract does. Every endpoint, including other parts of the
backend, is listed at /docs when the API is running.

Run from backend/: uv run python -m ocmer.api.openapi_export
"""

import json
from pathlib import Path

from fastapi import FastAPI

from ocmer.api.app import app
from ocmer.api.routes import ranges, runs, scenarios

SCHEMA_PATH = Path(__file__).resolve().parents[4] / "docs" / "api" / "openapi.json"


def render() -> str:
    # A separate app holding only the dashboard routers, with the main app's title and version, so
    # routers that other tasks add to the main app don't change this file.
    contract = FastAPI(title=app.title, description=app.description, version=app.version)
    contract.include_router(runs.router)
    contract.include_router(ranges.router)
    contract.include_router(scenarios.router)
    return json.dumps(contract.openapi(), indent=2) + "\n"


def main() -> None:
    SCHEMA_PATH.write_text(render(), encoding="utf-8", newline="\n")
    print(f"Wrote {SCHEMA_PATH}")


if __name__ == "__main__":
    main()

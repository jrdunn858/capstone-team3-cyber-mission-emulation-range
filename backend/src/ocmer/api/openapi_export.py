"""Write the API's OpenAPI schema to docs/api/openapi.json for contract review.

Run from backend/: uv run python -m ocmer.api.openapi_export
"""

import json
from pathlib import Path

from ocmer.api.app import app

SCHEMA_PATH = Path(__file__).resolve().parents[4] / "docs" / "api" / "openapi.json"


def render() -> str:
    return json.dumps(app.openapi(), indent=2) + "\n"


def main() -> None:
    SCHEMA_PATH.write_text(render(), encoding="utf-8", newline="\n")
    print(f"Wrote {SCHEMA_PATH}")


if __name__ == "__main__":
    main()

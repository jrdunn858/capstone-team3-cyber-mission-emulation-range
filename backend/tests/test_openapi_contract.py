"""docs/api/openapi.json must match the dashboard API as the code defines it. No database needed."""

from ocmer.api.openapi_export import SCHEMA_PATH, render


def test_openapi_json_is_current():
    # Compare with line endings normalized: Windows checkouts may store the file with CRLF.
    on_disk = SCHEMA_PATH.read_bytes().decode("utf-8").replace("\r\n", "\n")
    assert render() == on_disk, (
        "docs/api/openapi.json is out of date. Regenerate it: cd backend && uv run python -m ocmer.api.openapi_export"
    )

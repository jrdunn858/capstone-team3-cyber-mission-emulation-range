"""GET /api/scenarios/schema, the scenario format the dashboard's New scenario form is drawn from (5.5.2).

No database needed.
"""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ocmer.api.app import app
from ocmer.api.routes.scenarios import RESERVED_SCENARIO_IDS
from ocmer.config import settings

SCHEMA_PATH = Path(__file__).resolve().parents[2] / "data" / "scenario.schema.json"
EXAMPLE_PATH = Path(__file__).resolve().parents[2] / "data" / "scenario.example.json"


@pytest.fixture
def client():
    # Not entered as a context manager, so the app's startup step (the database) doesn't run.
    return TestClient(app)


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    """A data folder of the test's own, holding a copy of the format, which a test can change."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    (tmp_path / "scenario.schema.json").write_text(SCHEMA_PATH.read_text(encoding="utf-8"), encoding="utf-8")
    return tmp_path


def change_format(data_dir, change):
    path = data_dir / "scenario.schema.json"
    schema = json.loads(path.read_text(encoding="utf-8"))
    change(schema)
    path.write_text(json.dumps(schema), encoding="utf-8")
    return schema


def test_the_format_is_the_file_scenarios_are_checked_against(client):
    response = client.get("/api/scenarios/schema")

    assert response.status_code == 200
    assert response.json() == json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def test_the_format_keeps_the_files_order_so_the_form_shows_fields_in_it(client):
    response = client.get("/api/scenarios/schema")

    file_order = list(json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))["properties"])
    assert list(response.json()["properties"]) == file_order


def test_the_format_is_read_each_time_so_a_change_shows_at_once(client, data_dir):
    def add_steps(schema):
        schema["$defs"]["test_case"]["properties"]["steps"] = {"type": "array", "items": {"type": "string"}}

    changed = change_format(data_dir, add_steps)

    assert client.get("/api/scenarios/schema").json() == changed


def test_saving_checks_against_the_same_file_the_format_comes_from(client, data_dir):
    def shorter_names(schema):
        schema["properties"]["scenario_name"]["maxLength"] = 5

    change_format(data_dir, shorter_names)
    scenario = json.loads(EXAMPLE_PATH.read_text(encoding="utf-8"))

    response = client.post("/api/scenarios/validate", json=scenario)

    assert response.status_code == 422
    assert [error["path"] for error in response.json()["errors"]] == ["scenario_name"]
    assert client.get("/api/scenarios/schema").json()["properties"]["scenario_name"]["maxLength"] == 5


def test_a_missing_format_is_a_500_that_says_so(client, data_dir):
    (data_dir / "scenario.schema.json").unlink()

    response = client.get("/api/scenarios/schema")

    assert response.status_code == 500
    assert response.json() == {"detail": "The scenario format is missing from the server"}


def test_a_format_that_is_not_valid_json_is_a_500_that_says_so(client, data_dir):
    (data_dir / "scenario.schema.json").write_text("{ not json", encoding="utf-8")

    response = client.get("/api/scenarios/schema")

    assert response.status_code == 500
    assert response.json() == {"detail": "The scenario format on the server can't be read"}


def test_every_page_name_under_api_scenarios_is_a_reserved_scenario_id():
    """A fixed GET path under /api/scenarios/ hides the saved scenario with that ID, so saving refuses it."""
    # Every route the app has, from its OpenAPI document (app.routes holds included routers whole).
    page_names = {
        path.removeprefix("/api/scenarios/")
        for path, operations in app.openapi()["paths"].items()
        if path.startswith("/api/scenarios/")
        and "get" in operations
        and "/" not in path.removeprefix("/api/scenarios/")
        and "{" not in path
    }

    assert {"schema", "approval-counts"} <= page_names
    assert page_names <= RESERVED_SCENARIO_IDS
    # The dashboard's own page: /scenarios/new is the New scenario form.
    assert "new" in RESERVED_SCENARIO_IDS

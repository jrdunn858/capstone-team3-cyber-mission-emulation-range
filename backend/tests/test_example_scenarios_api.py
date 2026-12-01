"""GET /api/scenarios/examples, the example scenarios the New scenario form can start from (5.5.2).

No database needed.
"""

import copy
import json
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ocmer.api.app import app
from ocmer.api.deps import get_conn
from ocmer.config import settings
from ocmer.services.scenario_validation import validate_scenario

DATA = Path(__file__).resolve().parents[2] / "data"
EXAMPLE_FILES = sorted((DATA / "examples" / "valid").glob("*.json"))
CATALOG = json.loads((DATA / "ai" / "approved-templates.json").read_text(encoding="utf-8"))


@pytest.fixture
def client():
    # Not entered as a context manager, so the app's startup step (the database) doesn't run.
    return TestClient(app)


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    """A data folder of the test's own: the format, the example files and the AI catalog, which a test can change."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    shutil.copy(DATA / "scenario.schema.json", tmp_path / "scenario.schema.json")
    shutil.copytree(DATA / "examples" / "valid", tmp_path / "examples" / "valid")
    (tmp_path / "ai").mkdir()
    shutil.copy(DATA / "ai" / "approved-templates.json", tmp_path / "ai" / "approved-templates.json")
    return tmp_path


def listed(client):
    response = client.get("/api/scenarios/examples")
    assert response.status_code == 200
    return [(example["source"], example["example_id"]) for example in response.json()]


def test_the_example_files_come_first_then_the_ai_catalogs_templates(client):
    assert listed(client) == [
        *(("example_file", path.stem) for path in EXAMPLE_FILES),
        *(("ai_template", template["template_id"]) for template in CATALOG["templates"]),
    ]
    # Today's: four example files (the fourth, tool-network-check, from 2.6.2) and the catalog's two templates.
    assert len(EXAMPLE_FILES) == 4
    assert len(CATALOG["templates"]) == 2


def test_each_example_is_its_scenario_as_written_so_saving_takes_it(client):
    examples = client.get("/api/scenarios/examples").json()
    written = {path.stem: json.loads(path.read_text(encoding="utf-8")) for path in EXAMPLE_FILES}
    written |= {template["template_id"]: template["scenario"] for template in CATALOG["templates"]}

    for example in examples:
        assert example["scenario"] == written[example["example_id"]]
        validate_scenario(example["scenario"])


def test_an_example_without_a_description_has_none_rather_than_null(client):
    # The format refuses a null description, so the example can be sent back to POST /api/scenarios as it is.
    examples = {example["example_id"]: example for example in client.get("/api/scenarios/examples").json()}

    assert "description" not in examples["minimal-baseline"]["scenario"]
    assert "id" not in examples["minimal-baseline"]["scenario"]["vulnerability"]


def test_each_ai_template_lists_the_goals_draft_with_ai_offers_and_an_example_file_has_none(client):
    examples = client.get("/api/scenarios/examples").json()

    assert {example["example_id"]: example.get("supported_goals") for example in examples} == {
        **{path.stem: None for path in EXAMPLE_FILES},
        **{template["template_id"]: template["supported_goals"] for template in CATALOG["templates"]},
    }
    # Left out rather than null for an example file, as the format's own fields are.
    assert all("supported_goals" not in example for example in examples if example["source"] == "example_file")


def test_a_templates_goals_that_arent_text_are_left_out_and_the_log_says_so(client, data_dir, caplog):
    path = data_dir / "ai" / "approved-templates.json"
    catalog = json.loads(path.read_text(encoding="utf-8"))
    first, second = catalog["templates"]
    first["supported_goals"] = [first["supported_goals"][0], 7, "   "]
    del second["supported_goals"]
    path.write_text(json.dumps(catalog), encoding="utf-8")

    examples = client.get("/api/scenarios/examples").json()

    assert {example["example_id"]: example["supported_goals"] for example in examples if example["source"] == "ai_template"} == {
        first["template_id"]: [first["supported_goals"][0]],
        second["template_id"]: [],
    }
    assert f"AI template {first['template_id']}: 2 supported goal(s) that aren't text left out" in caplog.text
    assert f"AI template {second['template_id']} lists no supported goals" in caplog.text


def test_an_example_that_saving_would_refuse_is_left_out(client, data_dir):
    path = data_dir / "examples" / "valid" / "minimal-baseline.json"
    scenario = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps({**scenario, "target_template": "windows-unlisted-target"}), encoding="utf-8")
    (data_dir / "examples" / "valid" / "broken.json").write_text("{ not json", encoding="utf-8")
    (data_dir / "examples" / "valid" / "a-list.json").write_text("[]", encoding="utf-8")

    examples = listed(client)

    assert ("example_file", "minimal-baseline") not in examples
    assert ("example_file", "broken") not in examples
    assert ("example_file", "a-list") not in examples
    assert ("example_file", "multi-step-audit") in examples


def test_an_ai_template_that_saving_would_refuse_is_left_out(client, data_dir):
    path = data_dir / "ai" / "approved-templates.json"
    catalog = json.loads(path.read_text(encoding="utf-8"))
    valid = copy.deepcopy(catalog["templates"][1]["scenario"])
    del catalog["templates"][0]["scenario"]["test_cases"]
    # A valid scenario, but no template_id to name it by.
    catalog["templates"].append({"supported_goals": ["A template without an ID"], "scenario": valid})
    path.write_text(json.dumps(catalog), encoding="utf-8")

    examples = listed(client)

    assert [example for example in examples if example[0] == "ai_template"] == [
        ("ai_template", catalog["templates"][1]["template_id"])
    ]


def test_without_the_ai_catalog_the_example_files_are_still_listed(client, data_dir):
    (data_dir / "ai" / "approved-templates.json").write_text("{ not json", encoding="utf-8")

    assert listed(client) == [("example_file", path.stem) for path in EXAMPLE_FILES]


def test_without_the_example_folder_the_ai_templates_are_still_listed(client, data_dir, caplog):
    shutil.rmtree(data_dir / "examples")

    assert listed(client) == [("ai_template", template["template_id"]) for template in CATALOG["templates"]]
    # The server log says why there are no example files.
    assert "No example scenario files" in caplog.text


def test_a_new_example_shows_at_once(client, data_dir):
    scenario = json.loads(EXAMPLE_FILES[0].read_text(encoding="utf-8"))
    (data_dir / "examples" / "valid" / "zz-new.json").write_text(
        json.dumps({**scenario, "scenario_id": "scn-new-example"}), encoding="utf-8"
    )

    assert ("example_file", "zz-new") in listed(client)


@pytest.fixture
def no_database():
    """Saving opens its database connection first; the reserved ID is refused before it's used."""
    app.dependency_overrides[get_conn] = lambda: None
    yield
    app.dependency_overrides.pop(get_conn, None)


def test_examples_is_a_page_so_no_scenario_can_have_it_as_its_id(client, no_database):
    scenario = json.loads(EXAMPLE_FILES[0].read_text(encoding="utf-8"))

    for scenario_id in ("examples", "Examples"):
        response = client.post("/api/scenarios", json={**scenario, "scenario_id": scenario_id})
        assert response.status_code == 422
        assert [(error["path"], error["type"]) for error in response.json()["errors"]] == [
            ("scenario_id", "reserved_scenario_id")
        ]

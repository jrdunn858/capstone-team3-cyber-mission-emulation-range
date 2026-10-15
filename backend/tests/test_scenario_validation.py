"""Checks for the scenario file rules (tickets 2.1.1 and 2.1.2). No database needed."""

import copy
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from ocmer.api.schemas.scenarios import Scenario

DATA_DIR = Path(__file__).resolve().parents[2] / "data"
SCHEMA_PATH = DATA_DIR / "scenario.schema.json"


# Defined here as well as in conftest.py, so these checks don't depend on the
# database test setup.
@pytest.fixture
def example_data():
    return json.loads((DATA_DIR / "scenario.example.json").read_text(encoding="utf-8"))


# Every required field, as a path into the scenario file.
REQUIRED_PATHS = [
    ["scenario_format_version"],
    ["scenario_id"],
    ["scenario_name"],
    ["target_template"],
    ["vulnerability"],
    ["environment_config"],
    ["test_cases"],
    ["vulnerability", "name"],
    ["vulnerability", "version"],
    ["test_cases", 0, "test_case_id"],
    ["test_cases", 0, "action"],
    ["test_cases", 0, "expected_outcome"],
]


def test_example_file_is_valid(example_data):
    scenario = Scenario.model_validate(example_data)
    assert [case.test_case_id for case in scenario.test_cases] == ["tc-01", "tc-02"]


@pytest.mark.parametrize("path", REQUIRED_PATHS, ids=lambda p: ".".join(map(str, p)))
def test_missing_required_field_is_invalid(example_data, path):
    data = copy.deepcopy(example_data)
    parent = data
    for key in path[:-1]:
        parent = parent[key]
    del parent[path[-1]]
    with pytest.raises(ValidationError):
        Scenario.model_validate(data)


def test_duplicate_test_case_id_is_invalid(example_data):
    data = copy.deepcopy(example_data)
    data["test_cases"][1]["test_case_id"] = "tc-01"
    with pytest.raises(ValidationError, match="Duplicate test_case_id: tc-01"):
        Scenario.model_validate(data)


def test_blank_text_is_invalid(example_data):
    data = copy.deepcopy(example_data)
    data["test_cases"][0]["action"] = "   "
    with pytest.raises(ValidationError):
        Scenario.model_validate(data)


def test_unknown_field_is_invalid(example_data):
    data = copy.deepcopy(example_data)
    data["test_cases"][0]["expected_outcom"] = "typo"
    with pytest.raises(ValidationError):
        Scenario.model_validate(data)


def test_json_schema_file_lists_the_same_required_fields():
    # Keeps data/scenario.schema.json and the Pydantic model from drifting apart.
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    assert set(schema["required"]) == {
        name for name, field in Scenario.model_fields.items() if field.is_required()
    }
    assert set(schema["$defs"]["test_case"]["required"]) == {"test_case_id", "action", "expected_outcome"}

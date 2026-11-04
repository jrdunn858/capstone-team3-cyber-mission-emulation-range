"""Checks for the scenario file rules (tickets 2.1.1 and 2.1.2) and shared validator (2.2.1). No database needed."""

import copy
import json
from pathlib import Path

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from ocmer.api.routes import ollama, scenarios
from ocmer.api.schemas.scenarios import Scenario
from ocmer.db.scenarios import UnknownTargetTemplate as DbUnknownTargetTemplate
from ocmer.services.scenario_validation import (
    ScenarioValidationError,
    UnknownTargetTemplate,
    check_scenario,
    load_scenario_file,
    validate_candidate_scenario,
    validate_scenario,
    validate_scenario_file,
)

DATA_DIR = Path(__file__).resolve().parents[2] / "data"
SCHEMA_PATH = DATA_DIR / "scenario.schema.json"
EXAMPLE_PATH = DATA_DIR / "scenario.example.json"


# Defined here as well as in conftest.py, so these checks don't depend on the
# database test setup.
@pytest.fixture
def example_data():
    return json.loads(EXAMPLE_PATH.read_text(encoding="utf-8"))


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
    with pytest.raises(ScenarioValidationError):
        validate_scenario(data)


def test_duplicate_test_case_id_is_invalid(example_data):
    data = copy.deepcopy(example_data)
    data["test_cases"][1]["test_case_id"] = "tc-01"
    with pytest.raises(ValidationError, match="Duplicate test_case_id: tc-01"):
        Scenario.model_validate(data)
    with pytest.raises(ScenarioValidationError, match="Duplicate test_case_id: tc-01"):
        validate_scenario(data)


def test_blank_text_is_invalid(example_data):
    data = copy.deepcopy(example_data)
    data["test_cases"][0]["action"] = "   "
    with pytest.raises(ValidationError):
        Scenario.model_validate(data)
    with pytest.raises(ScenarioValidationError):
        validate_scenario(data)


def test_unknown_field_is_invalid(example_data):
    data = copy.deepcopy(example_data)
    data["test_cases"][0]["expected_outcom"] = "typo"
    with pytest.raises(ValidationError):
        Scenario.model_validate(data)
    with pytest.raises(ScenarioValidationError) as exc_info:
        validate_scenario(data)
    assert any(issue.path == "test_cases[0].expected_outcom" for issue in exc_info.value.errors)

    top_level_extra = copy.deepcopy(example_data)
    top_level_extra["unknown_top_field"] = "unexpected"
    with pytest.raises(ScenarioValidationError) as top_exc:
        validate_scenario(top_level_extra)
    assert any(issue.path == "unknown_top_field" for issue in top_exc.value.errors)

    vuln_extra = copy.deepcopy(example_data)
    vuln_extra["vulnerability"]["severity"] = "high"
    with pytest.raises(ScenarioValidationError) as vuln_exc:
        validate_scenario(vuln_extra)
    assert any(issue.path == "vulnerability.severity" for issue in vuln_exc.value.errors)


def test_unknown_target_template_is_rejected(example_data):
    assert UnknownTargetTemplate is DbUnknownTargetTemplate
    data = copy.deepcopy(example_data)
    data["target_template"] = "windows-unlisted-target"
    with pytest.raises(UnknownTargetTemplate) as exc_info:
        validate_scenario(data)

    assert exc_info.value.errors[0].path == "target_template"
    assert exc_info.value.errors[0].error_type == "unknown_target_template"

    result = check_scenario(data)
    assert result.valid is False
    assert any(issue.path == "target_template" for issue in result.errors)

    invalid_example = DATA_DIR / "examples" / "invalid" / "unknown-target-template.json"
    with pytest.raises(UnknownTargetTemplate):
        validate_scenario_file(invalid_example)


def test_json_schema_file_lists_the_same_required_fields():
    # Keeps data/scenario.schema.json and the Pydantic model from drifting apart.
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    assert set(schema["required"]) == {
        name for name, field in Scenario.model_fields.items() if field.is_required()
    }
    assert set(schema["$defs"]["test_case"]["required"]) == {"test_case_id", "action", "expected_outcome"}


def test_shared_validator_accepts_dict_json_and_path(example_data):
    from_dict = validate_scenario(example_data)
    from_json = validate_scenario(json.dumps(example_data))
    from_file = validate_scenario_file(EXAMPLE_PATH)
    from_path = validate_scenario(EXAMPLE_PATH)
    assert from_dict == from_json == from_file == from_path

    result = check_scenario(example_data)
    assert result.valid is True
    assert result.scenario == from_dict
    assert result.errors == ()


def test_shared_validator_rejects_invalid_json_and_records_errors(example_data):
    with pytest.raises(ScenarioValidationError) as exc_info:
        validate_scenario("{not valid json")
    assert exc_info.value.errors[0].error_type == "json_invalid"

    bad = copy.deepcopy(example_data)
    del bad["scenario_name"]
    result = check_scenario(bad)
    assert result.valid is False
    assert result.scenario is None
    assert any(issue.path == "scenario_name" for issue in result.errors)


def test_ai_planner_candidate_scenario_uses_shared_validator(example_data):
    fenced = f"```json\n{json.dumps(example_data, indent=2)}\n```"
    validated = validate_candidate_scenario(fenced)
    assert validated.scenario_id == example_data["scenario_id"]

    invalid_candidate = copy.deepcopy(example_data)
    invalid_candidate["test_cases"] = []
    with pytest.raises(ScenarioValidationError) as exc_info:
        validate_candidate_scenario(json.dumps(invalid_candidate))
    assert any(issue.path == "test_cases" for issue in exc_info.value.errors)


def test_api_validate_and_plan_scenario_endpoints(example_data):
    validated = scenarios.validate_scenario_endpoint(example_data)
    assert validated.scenario_id == example_data["scenario_id"]

    bad = copy.deepcopy(example_data)
    bad["scenario_format_version"] = "2.0"
    # The app answers this error with a 422 listing each problem and its field (ScenarioInvalid in
    # ocmer.api.app; see tests/test_scenarios_api.py).
    with pytest.raises(ScenarioValidationError) as exc_info:
        scenarios.validate_scenario_endpoint(bad)
    assert [issue.path for issue in exc_info.value.errors] == ["scenario_format_version"]

    # AI planner endpoint uses the same validator on Ollama's candidate scenario.
    plan_ok = ollama.validate_generated_candidate_scenario("test-model", json.dumps(example_data))
    assert plan_ok.scenario.scenario_id == example_data["scenario_id"]

    with pytest.raises(HTTPException) as plan_exc:
        ollama.validate_generated_candidate_scenario("test-model", json.dumps(bad))
    assert plan_exc.value.status_code == 422
    assert plan_exc.value.detail["valid"] is False


def test_cli_validator_script(example_data, tmp_path, capsys):
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from scripts.validate_scenario import main as cli_main

    assert cli_main([str(EXAMPLE_PATH)]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["valid"] is True
    assert out["scenario_id"] == example_data["scenario_id"]

    invalid_path = tmp_path / "invalid.scenario.json"
    bad = copy.deepcopy(example_data)
    bad["test_cases"][1]["test_case_id"] = "tc-01"
    invalid_path.write_text(json.dumps(bad), encoding="utf-8")

    assert cli_main([str(invalid_path)]) == 1
    err = capsys.readouterr().err
    assert "Duplicate test_case_id: tc-01" in err


def test_cli_load_scenario_command_confirms_valid_and_rejects_invalid(
    example_data, tmp_path, capsys, monkeypatch
):
    import io
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from scripts.load_scenario import main as load_main

    # Loading a valid scenario file confirms it is loaded and exits with 0.
    assert load_scenario_file(EXAMPLE_PATH) == validate_scenario_file(EXAMPLE_PATH)
    assert load_main([str(EXAMPLE_PATH)]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["loaded"] is True
    assert out["valid"] is True
    assert out["status"] == "loaded"
    assert out["scenario_id"] == example_data["scenario_id"]
    assert out["scenario_name"] == example_data["scenario_name"]
    assert "loaded and validated successfully" in out["message"]

    # Every valid example file in data/examples/valid loads cleanly with exit code 0.
    valid_dir = DATA_DIR / "examples" / "valid"
    for valid_file in sorted(valid_dir.glob("*.json")):
        assert load_main([str(valid_file)]) == 0
        valid_out = json.loads(capsys.readouterr().out)
        assert valid_out["loaded"] is True
        assert valid_out["valid"] is True

    # Loading valid JSON from stdin ('-') also confirms it is loaded.
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(example_data)))
    assert load_main(["-"]) == 0
    stdin_out = json.loads(capsys.readouterr().out)
    assert stdin_out["loaded"] is True
    assert stdin_out["scenario_id"] == example_data["scenario_id"]

    # Every invalid example file in data/examples/invalid prints the validation error and exits non-zero.
    invalid_dir = DATA_DIR / "examples" / "invalid"
    for invalid_file in sorted(invalid_dir.glob("*.json")):
        exit_code = load_main([str(invalid_file)])
        captured = capsys.readouterr()
        assert exit_code != 0
        assert captured.out == ""
        assert "error: Scenario validation failed" in captured.err

    # A missing file prints a file validation error and exits with non-zero code.
    missing_path = tmp_path / "does-not-exist.scenario.json"
    assert load_main([str(missing_path)]) == 1
    missing_err = capsys.readouterr().err
    assert "Could not read scenario file" in missing_err


def test_invalid_scenario_does_not_start_a_run(example_data):
    from ocmer.db.runs import create_run_for_scenario
    from ocmer.db.scenarios import save_scenario

    executed_queries = []

    class FakeConn:
        def execute(self, sql, params=()):
            executed_queries.append((sql, params))
            raise AssertionError("Database should not be queried when scenario validation fails")

        def transaction(self):
            raise AssertionError("Transaction should not be opened when scenario validation fails")

    invalid_data = copy.deepcopy(example_data)
    del invalid_data["vulnerability"]

    with pytest.raises(ScenarioValidationError):
        save_scenario(FakeConn(), invalid_data)  # type: ignore[arg-type]

    with pytest.raises(ScenarioValidationError):
        create_run_for_scenario(FakeConn(), invalid_data)  # type: ignore[arg-type]

    assert executed_queries == []


class _FakeResult:
    def __init__(self, rows):
        self._rows = list(rows)

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)


class _InMemoryScenarioConn:
    """Minimal in-memory connection matching the SQL queries in ocmer.db.scenarios."""

    def __init__(self):
        self.templates = {"linux-basic": "tpl-1"}
        self.vulnerabilities = {}
        self.configs = {}
        self.plans = {}
        self.test_cases = {}
        self.plan_cases = []
        self._seq = 0

    def _next_id(self, prefix: str) -> str:
        self._seq += 1
        return f"{prefix}-{self._seq}"

    def transaction(self):
        from contextlib import nullcontext

        return nullcontext()

    def execute(self, sql: str, params=()):
        q = " ".join(sql.split())
        if "SELECT template_id FROM ocmer.target_templates" in q:
            tpl_id = self.templates.get(params[0])
            return _FakeResult([(tpl_id,)] if tpl_id else [])
        if "SELECT vulnerability_id FROM ocmer.vulnerabilities" in q:
            vuln_id = self.vulnerabilities.get(params[0])
            return _FakeResult([(vuln_id,)] if vuln_id else [])
        if "SELECT plan_id, config_id FROM ocmer.test_plans" in q:
            key, title, _ = params
            matches = [
                (pid, p["config_id"])
                for pid, p in self.plans.items()
                if p["scenario_key"] == key or p["title"] == title
            ]
            matches.sort(key=lambda item: self.plans[item[0]]["scenario_key"] != key)
            return _FakeResult(matches)
        if "INSERT INTO ocmer.environment_configurations" in q:
            cid = self._next_id("cfg")
            self.configs[cid] = {
                "template_id": params[0],
                "config_name": params[1],
                "settings": json.loads(params[2]),
            }
            return _FakeResult([(cid,)])
        if "UPDATE ocmer.environment_configurations" in q:
            cid = params[3]
            self.configs[cid] = {
                "template_id": params[0],
                "config_name": params[1],
                "settings": json.loads(params[2]),
            }
            return _FakeResult([])
        if "DELETE FROM ocmer.environment_configurations" in q:
            cid = params[0]
            self.configs.pop(cid, None)
            for pid, p in list(self.plans.items()):
                if p["config_id"] == cid:
                    del self.plans[pid]
            return _FakeResult([])
        if "INSERT INTO ocmer.test_plans" in q:
            pid = self._next_id("plan")
            self.plans[pid] = {
                "scenario_key": params[0],
                "config_id": params[1],
                "title": params[2],
                "description": params[3],
                "scenario_format_version": params[4],
                "vulnerability_id": params[5],
                "vulnerability_code": params[6],
                "vulnerability_name": params[7],
                "vulnerability_version": params[8],
            }
            return _FakeResult([(pid,)])
        if "UPDATE ocmer.test_plans" in q:
            pid = params[8]
            self.plans[pid].update(
                {
                    "scenario_key": params[0],
                    "title": params[1],
                    "description": params[2],
                    "scenario_format_version": params[3],
                    "vulnerability_id": params[4],
                    "vulnerability_code": params[5],
                    "vulnerability_name": params[6],
                    "vulnerability_version": params[7],
                }
            )
            return _FakeResult([])
        if "WITH removed AS ( DELETE FROM ocmer.test_plan_cases" in q:
            pid = params[0]
            removed_ids = {row["test_case_id"] for row in self.plan_cases if row["plan_id"] == pid}
            self.plan_cases = [row for row in self.plan_cases if row["plan_id"] != pid]
            for tcid in removed_ids:
                self.test_cases.pop(tcid, None)
            return _FakeResult([])
        if "INSERT INTO ocmer.test_cases" in q:
            tcid = self._next_id("tc")
            self.test_cases[tcid] = {
                "vulnerability_id": params[0],
                "name": params[1],
                "objective": params[2],
                "expected_outcome_detail": params[3],
            }
            return _FakeResult([(tcid,)])
        if "INSERT INTO ocmer.test_plan_cases" in q:
            self.plan_cases.append(
                {
                    "plan_id": params[0],
                    "test_case_id": params[1],
                    "test_case_key": params[2],
                    "execution_order": params[3],
                }
            )
            return _FakeResult([])
        if "SELECT p.plan_id, p.scenario_key, p.scenario_format_version" in q:
            lookup = params[0]
            matches = []
            for pid, p in self.plans.items():
                if p["scenario_key"] == lookup or p["title"] == lookup:
                    cfg = self.configs[p["config_id"]]
                    tpl_key = next(k for k, v in self.templates.items() if v == cfg["template_id"])
                    matches.append(
                        (
                            pid,
                            p["scenario_key"],
                            p["scenario_format_version"],
                            p["title"],
                            p["description"],
                            tpl_key,
                            p["vulnerability_code"],
                            p["vulnerability_name"],
                            p["vulnerability_version"],
                            cfg["settings"],
                        )
                    )
            matches.sort(key=lambda row: row[1] != lookup)
            return _FakeResult(matches[:1])
        if "SELECT pc.test_case_key, tc.objective, tc.expected_outcome_detail" in q:
            pid = params[0]
            linked = [row for row in self.plan_cases if row["plan_id"] == pid]
            linked.sort(key=lambda row: row["execution_order"])
            rows = [
                (
                    row["test_case_key"],
                    self.test_cases[row["test_case_id"]]["objective"],
                    self.test_cases[row["test_case_id"]]["expected_outcome_detail"],
                )
                for row in linked
            ]
            return _FakeResult(rows)
        if "SELECT scenario_key FROM ocmer.test_plans ORDER BY created_at" in q:
            return _FakeResult([(p["scenario_key"],) for p in self.plans.values()])
        raise AssertionError(f"Unexpected query: {q}")


def test_save_and_load_round_trip_and_update_existing_scenario(example_data):
    from ocmer.db.scenarios import list_scenarios, load_scenario, save_scenario

    conn = _InMemoryScenarioConn()
    original = Scenario.model_validate(example_data)
    plan_id = save_scenario(conn, original)  # type: ignore[arg-type]

    reloaded = load_scenario(conn, original.scenario_id)  # type: ignore[arg-type]
    assert reloaded == original
    assert reloaded.model_dump(exclude_none=True) == example_data
    assert load_scenario(conn, original.scenario_name) == original  # type: ignore[arg-type]

    # Saving again when the scenario name already exists updates it rather than duplicating it.
    updated_data = copy.deepcopy(example_data)
    updated_data["description"] = "Updated description"
    updated_data["environment_config"] = {"os_version": "ubuntu-24.04", "ssh_password_auth": "no"}
    updated_data["test_cases"] = [
        {
            "test_case_id": "tc-01",
            "action": "Verify sshd_config disables password auth",
            "expected_outcome": "PasswordAuthentication no is configured",
        }
    ]
    updated = Scenario.model_validate(updated_data)
    updated_plan_id = save_scenario(conn, updated)  # type: ignore[arg-type]

    assert updated_plan_id == plan_id
    assert len(conn.plans) == 1
    assert len(conn.configs) == 1
    assert len(conn.test_cases) == 1
    assert load_scenario(conn, updated.scenario_id) == updated  # type: ignore[arg-type]
    assert load_scenario(conn, updated.scenario_name) == updated  # type: ignore[arg-type]
    assert list_scenarios(conn) == [updated]  # type: ignore[arg-type]



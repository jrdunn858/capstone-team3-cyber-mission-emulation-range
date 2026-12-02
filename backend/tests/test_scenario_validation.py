"""Checks for the scenario file rules (tickets 2.1.1 and 2.1.2) and shared validator (2.2.1). No database needed."""

import copy
import json
from pathlib import Path
from typing import get_args

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from ocmer.api.routes import ollama, scenarios
from ocmer.api.schemas import scenarios as scenario_schemas
from ocmer.api.schemas.scenarios import (
    EXIT_CODE_MAX,
    EXIT_CODE_MIN,
    STEP_ACTION_TYPE_MAX,
    STEP_COMMAND_MAX,
    STEP_EXPECTED_OUTPUT_MAX,
    STEP_TIMEOUT_DEFAULT,
    STEP_TIMEOUT_MAX,
    STEP_TIMEOUT_MIN,
    TOOL_IMAGE_MAX,
    TOOL_IMAGE_PATTERN,
    Profile,
    Replicas,
    Scenario,
    StepPlace,
    TestStep as Step,  # not "TestStep" here, or pytest takes it for a class of tests
)
from ocmer.services.range_lifecycle import PROFILE_CONFIG_DIRS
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
    assert set(schema["$defs"]["test_case"]["required"]) == {
        name for name, field in scenario_schemas.TestCase.model_fields.items() if field.is_required()
    }
    assert set(schema["$defs"]["test_step"]["required"]) == {
        name for name, field in scenario_schemas.TestStep.model_fields.items() if field.is_required()
    }
    step_props = schema["$defs"]["test_step"]["properties"]
    assert set(step_props) == set(Step.model_fields)
    assert step_props["action_type"]["enum"] == ["CLI_COMMAND"]
    assert step_props["action_type"]["maxLength"] == STEP_ACTION_TYPE_MAX
    assert step_props["command"]["maxLength"] == STEP_COMMAND_MAX
    assert step_props["expected_output"]["maxLength"] == STEP_EXPECTED_OUTPUT_MAX
    assert step_props["expected_exit_code"]["minimum"] == EXIT_CODE_MIN
    assert step_props["expected_exit_code"]["maximum"] == EXIT_CODE_MAX
    # The New scenario form starts each step's exit code at 0, the usual one for success.
    assert step_props["expected_exit_code"]["default"] == 0
    assert step_props["timeout_seconds"]["minimum"] == STEP_TIMEOUT_MIN
    assert step_props["timeout_seconds"]["maximum"] == STEP_TIMEOUT_MAX


def test_profiles_and_replicas_match_the_lifecycle():
    """The format, the model and the range lifecycle allow the same profiles, and the same replicas."""
    settings = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))["properties"]["environment_config"]
    assert settings["properties"]["profile"]["enum"] == list(get_args(Profile))
    assert set(get_args(Profile)) == set(PROFILE_CONFIG_DIRS)
    assert settings["properties"]["replicas"]["enum"] == list(get_args(Replicas))
    assert get_args(Replicas) == ("1", "2", "3", "4", "5")
    # Settings are text, so other names stay allowed with text values.
    assert settings["additionalProperties"] == {"type": "string"}


def test_tool_image_and_run_in_match_the_model():
    """2.6.2: the format file and the model allow the same tool images, and the same places for a step."""
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    tool_image = schema["properties"]["environment_config"]["properties"]["tool_image"]
    assert tool_image["pattern"] == TOOL_IMAGE_PATTERN
    assert tool_image["maxLength"] == TOOL_IMAGE_MAX
    run_in = schema["$defs"]["test_step"]["properties"]["run_in"]
    assert run_in["enum"] == list(get_args(StepPlace)) == ["target", "tool"]
    # No default: the New scenario form leaves it empty, which means the target, so a step that doesn't
    # say where it runs is saved from the form just as it was written.
    assert "default" not in run_in
    assert "run_in" not in schema["$defs"]["test_step"]["required"]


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


def test_cli_list_scenarios_command_shows_name_template_and_approval_status(capsys, monkeypatch):
    import sys
    import psycopg

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import scripts.list_scenarios as list_scenarios_script
    from ocmer.api.schemas.saved_scenarios import ScenarioSummary
    from ocmer.db.scenarios import list_saved_scenarios

    class FakeDictCursor:
        def __init__(self, rows):
            self._rows = rows

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def execute(self, sql, params=()):
            assert "FROM ocmer.test_plans" in sql
            return list(self._rows)

    class FakeListConn:
        def __init__(self, rows):
            self.rows = rows

        def cursor(self, *, row_factory=None):
            assert row_factory is not None
            return FakeDictCursor(self.rows)

    empty_conn = FakeListConn([])
    assert list_saved_scenarios(empty_conn) == []  # type: ignore[arg-type]
    assert list_scenarios_script.main([], conn=empty_conn) == 0  # type: ignore[arg-type]
    assert json.loads(capsys.readouterr().out) == {
        "scenarios": [],
        "count": 0,
        "message": "No saved scenarios found.",
    }

    populated_conn = FakeListConn(
        [
            {
                "scenario_id": "scn-01",
                "scenario_name": "SSH Password Authentication Check",
                "target_template": "linux-basic",
                "approval_status": "approved",
                "run_count": 2,
            },
            {
                "scenario_id": "scn-02",
                "scenario_name": "Draft Target Check",
                "target_template": "linux-basic",
                "approval_status": "pending_approval",
                "run_count": 0,
            },
            {
                "scenario_id": "scn-03",
                "scenario_name": "Rejected Target Check",
                "target_template": "linux-basic",
                "approval_status": "rejected",
                "run_count": 0,
            },
        ]
    )
    summaries = list_saved_scenarios(populated_conn)  # type: ignore[arg-type]
    assert summaries == [
        ScenarioSummary(
            scenario_id="scn-01",
            scenario_name="SSH Password Authentication Check",
            target_template="linux-basic",
            approval_status="approved",
            run_count=2,
        ),
        ScenarioSummary(
            scenario_id="scn-02",
            scenario_name="Draft Target Check",
            target_template="linux-basic",
            approval_status="pending_approval",
            run_count=0,
        ),
        ScenarioSummary(
            scenario_id="scn-03",
            scenario_name="Rejected Target Check",
            target_template="linux-basic",
            approval_status="rejected",
            run_count=0,
        ),
    ]

    assert list_scenarios_script.main([], conn=populated_conn) == 0  # type: ignore[arg-type]
    out = json.loads(capsys.readouterr().out)
    assert out == {
        "scenarios": [
            {
                "scenario_id": "scn-01",
                "scenario_name": "SSH Password Authentication Check",
                "target_template": "linux-basic",
                "approval_status": "approved",
                "run_count": 2,
            },
            {
                "scenario_id": "scn-02",
                "scenario_name": "Draft Target Check",
                "target_template": "linux-basic",
                "approval_status": "pending_approval",
                "run_count": 0,
            },
            {
                "scenario_id": "scn-03",
                "scenario_name": "Rejected Target Check",
                "target_template": "linux-basic",
                "approval_status": "rejected",
                "run_count": 0,
            },
        ],
        "count": 3,
        "message": "3 saved scenario(s) found.",
    }

    def unreachable_db(_url):
        raise psycopg.OperationalError("connection refused")

    monkeypatch.setattr(list_scenarios_script, "prepare_database", unreachable_db)
    assert list_scenarios_script.main([]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "error: could not reach PostgreSQL: connection refused" in captured.err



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


def test_cli_run_scenario_creates_run_record_and_hands_test_plan_to_lifecycle(
    example_data, capsys, monkeypatch
):
    import sys
    from contextlib import nullcontext

    import psycopg

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import ocmer.db.runs as runs_module
    import scripts.run_scenario as run_scenario_script
    from ocmer.db.runs import NewRun, PlanNotApproved, build_test_plan, run_scenario
    from ocmer.services.range_lifecycle import RangeError

    scenario = Scenario.model_validate(
        {
            **example_data,
            "environment_config": {**example_data["environment_config"], "profile": "lab"},
        }
    )

    class FakeLookupResult:
        def __init__(self, row):
            self._row = row

        def fetchone(self):
            return self._row

    class FakeConn:
        def __init__(self, approval_status="approved"):
            self.approval_status = approval_status
            self.created_runs = []
            self.provisioning_settings = []
            self.finished_runs = []

        def execute(self, _sql, params=()):
            if params[0] in (scenario.scenario_id, scenario.scenario_name):
                return FakeLookupResult(("plan-1", scenario.scenario_id))
            return FakeLookupResult(None)

        def transaction(self):
            return nullcontext()

    class FakeLifecycle:
        def __init__(self, fail_on_create=False):
            self.calls = []
            self.fail_on_create = fail_on_create

        def create(
            self,
            range_id: str,
            profile: str = "baseline",
            replicas: int = 1,
            tool_image: str | None = None,
            target_type: str = "linux-basic",
        ):
            self.calls.append(("create", range_id, profile, replicas))
            if self.fail_on_create:
                raise RangeError("docker daemon unavailable")
            return {
                "range_id": range_id,
                "status": "created",
                "profile": profile,
                "replicas": replicas,
                "containers": [],
            }

        def start(self, range_id: str):
            self.calls.append(("start", range_id))
            return {
                "range_id": range_id,
                "status": "running",
                "containers": [{"name": f"ocmer-{range_id}-linux-target-1", "state": "running"}],
            }

    def fake_create_run(conn, plan_id, *, run_key=None):
        if conn.approval_status != "approved":
            state = "waiting for approval" if conn.approval_status == "pending_approval" else conn.approval_status
            raise PlanNotApproved(f"Scenario {scenario.scenario_id} is {state}; only approved scenarios can be run")
        assigned_key = run_key or "run-20261107-120000-000001"
        conn.created_runs.append((plan_id, assigned_key))
        return NewRun(execution_id="exec-1", run_key=assigned_key, status="pending")

    monkeypatch.setattr(runs_module, "create_run", fake_create_run)
    monkeypatch.setattr(runs_module, "load_scenario", lambda _conn, _key: scenario)
    # 4.5.1 saves the resolved profile and replicas on the pending run before provisioning.
    monkeypatch.setattr(
        runs_module,
        "record_provisioning_settings",
        lambda conn, run_key, *, profile, replicas: conn.provisioning_settings.append((run_key, profile, replicas)),
    )
    monkeypatch.setattr(
        runs_module,
        "finish_run",
        # 5.14.1: an error run is finished with the reason.
        lambda conn, run_key, status, *, error_reason=None: conn.finished_runs.append(
            (run_key, status, error_reason)
        ),
    )

    # 1. Running an approved scenario creates a run record and hands the test plan to the lifecycle interface.
    approved_conn = FakeConn(approval_status="approved")
    lifecycle = FakeLifecycle()
    exit_code = run_scenario_script.main(
        [scenario.scenario_id, "--run-key", "run-20261107-120000-000001", "--replicas", "2", "--start"],
        conn=approved_conn,  # type: ignore[arg-type]
        lifecycle=lifecycle,  # type: ignore[arg-type]
    )
    assert exit_code == 0
    out = json.loads(capsys.readouterr().out)
    assert out["run_key"] == "run-20261107-120000-000001"
    assert out["status"] == "pending"
    assert out["scenario_id"] == scenario.scenario_id
    assert out["profile"] == "lab"
    assert out["replicas"] == 2
    assert len(out["test_cases"]) == len(scenario.test_cases)
    assert out["environment"]["status"] == "running"
    assert approved_conn.created_runs == [("plan-1", "run-20261107-120000-000001")]
    assert approved_conn.provisioning_settings == [("run-20261107-120000-000001", "lab", 2)]
    assert lifecycle.calls == [
        ("create", "run-20261107-120000-000001", "lab", 2),
        ("start", "run-20261107-120000-000001"),
    ]

    # 2. Running an unapproved scenario (pending_approval or rejected) is refused and never touches lifecycle.
    for unapproved_status, expected_phrase in (
        ("pending_approval", "waiting for approval"),
        ("rejected", "rejected"),
    ):
        unapproved_conn = FakeConn(approval_status=unapproved_status)
        unapproved_lifecycle = FakeLifecycle()
        with pytest.raises(PlanNotApproved, match=expected_phrase):
            build_test_plan(unapproved_conn, scenario.scenario_id)  # type: ignore[arg-type]

        code = run_scenario_script.main(
            [scenario.scenario_id],
            conn=unapproved_conn,  # type: ignore[arg-type]
            lifecycle=unapproved_lifecycle,  # type: ignore[arg-type]
        )
        captured = capsys.readouterr()
        assert code == 1
        assert captured.out == ""
        assert expected_phrase in captured.err
        assert unapproved_conn.created_runs == []
        assert unapproved_lifecycle.calls == []

    # 3. If lifecycle provisioning fails with RangeError, the run record is marked 'error'.
    failing_conn = FakeConn(approval_status="approved")
    with pytest.raises(RangeError):
        run_scenario(
            failing_conn,  # type: ignore[arg-type]
            scenario.scenario_id,
            lifecycle=FakeLifecycle(fail_on_create=True),  # type: ignore[arg-type]
            run_key="run-20261107-120000-000002",
        )
    assert failing_conn.finished_runs == [
        ("run-20261107-120000-000002", "error", "The environment couldn't be created: docker daemon unavailable")
    ]

    # 4. Invalid run key, unknown scenario, or unreachable database exits with code 1.
    assert run_scenario_script.main([scenario.scenario_id, "--run-key", "bad-key"], conn=approved_conn) == 1  # type: ignore[arg-type]
    assert "must start with 'run-'" in capsys.readouterr().err

    assert run_scenario_script.main(["scn-does-not-exist"], conn=approved_conn, lifecycle=lifecycle) == 1  # type: ignore[arg-type]
    assert "Scenario scn-does-not-exist not found" in capsys.readouterr().err

    def unreachable_db(_url):
        raise psycopg.OperationalError("connection refused")

    monkeypatch.setattr(run_scenario_script, "prepare_database", unreachable_db)
    assert run_scenario_script.main([scenario.scenario_id]) == 1
    assert "error: could not reach PostgreSQL: connection refused" in capsys.readouterr().err


def test_cli_generate_scenario_loads_candidate_and_handles_unavailable_planner(
    capsys, monkeypatch
):
    import io
    import sys

    import httpx
    import psycopg

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import scripts.generate_scenario as generate_scenario_script
    from ocmer.services.scenario_generation import load_template_catalog

    catalog = load_template_catalog()
    template = catalog["templates"][0]
    goal = template["supported_goals"][0]
    candidate = copy.deepcopy(template["scenario"])
    candidate["scenario_id"] = "scn-ai-ubuntu-check"
    candidate["scenario_name"] = "AI Ubuntu 24.04 verification"

    monkeypatch.setattr(ollama.settings, "ollama_base_url", "http://ollama.test:11434")
    monkeypatch.setattr(ollama.settings, "ollama_model", "test-model")
    real_async_client = httpx.AsyncClient

    def install_ollama_handler(handler):
        def create_client(**kwargs):
            return real_async_client(
                transport=httpx.MockTransport(handler),
                **kwargs,
            )

        monkeypatch.setattr(ollama.httpx, "AsyncClient", create_client)

    def valid_ollama_handler(request):
        assert request.method == "POST"
        assert str(request.url) == "http://ollama.test:11434/api/generate"
        payload = json.loads(request.content)
        assert payload["model"] == "test-model"
        assert payload["stream"] is False
        assert payload["format"] == "json"
        assert json.dumps(goal) in payload["prompt"]
        return httpx.Response(
            200,
            json={
                "model": "test-model",
                "response": json.dumps(
                    {
                        "supported": True,
                        "template_id": template["template_id"],
                        "candidate": candidate,
                    }
                ),
                "done": True,
            },
        )

    # 1. Valid goal as CLI argument returns and loads the candidate scenario from the AI planner.
    install_ollama_handler(valid_ollama_handler)
    assert generate_scenario_script.main([goal]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["loaded"] is True
    assert out["valid"] is True
    assert out["status"] == "loaded"
    assert out["goal"] == goal
    assert out["model"] == "test-model"
    assert out["template_id"] == template["template_id"]
    assert out["scenario_id"] == candidate["scenario_id"]
    assert out["scenario_name"] == candidate["scenario_name"]
    assert out["target_template"] == candidate["target_template"]
    assert out["test_cases"] == ["tc-01"]
    assert out["candidate"] == candidate
    assert out["scenario"] == candidate
    assert "generated and loaded successfully" in out["message"]

    # 2. Reading the goal from stdin ('-') also loads the candidate scenario.
    monkeypatch.setattr(sys, "stdin", io.StringIO(f"  {goal}\n"))
    assert generate_scenario_script.main(["-"]) == 0
    stdin_out = json.loads(capsys.readouterr().out)
    assert stdin_out["loaded"] is True
    assert stdin_out["candidate"] == candidate

    # 3. When the AI planner is unavailable (connection failure, timeout, or HTTP error),
    # the CLI shows an error and no scenario is created.
    class NeverTouchDbConn:
        def execute(self, *_args, **_kwargs):
            raise AssertionError("No scenario should be saved when the AI planner is unavailable")

        def transaction(self):
            raise AssertionError("No transaction should open when the AI planner is unavailable")

    for error_handler, expected_error in (
        (
            lambda req: (_ for _ in ()).throw(httpx.ConnectError("Connection refused", request=req)),
            "Could not reach Ollama",
        ),
        (
            lambda req: (_ for _ in ()).throw(httpx.ReadTimeout("Timed out", request=req)),
            "Ollama took too long to generate a response",
        ),
        (
            lambda _req: httpx.Response(404, json={"error": "model not found"}),
            "Ollama could not find the model or endpoint",
        ),
    ):
        install_ollama_handler(error_handler)
        code = generate_scenario_script.main([goal], conn=NeverTouchDbConn())  # type: ignore[arg-type]
        captured = capsys.readouterr()
        assert code == 1
        assert captured.out == ""
        assert expected_error in captured.err

    # 4. Blank goals, unsupported goals, and invalid AI candidate responses show an error and create no scenario.
    assert generate_scenario_script.main(["   "], conn=NeverTouchDbConn()) == 1  # type: ignore[arg-type]
    blank_captured = capsys.readouterr()
    assert blank_captured.out == ""
    assert "Enter a goal containing more than whitespace" in blank_captured.err

    install_ollama_handler(
        lambda _req: httpx.Response(
            200,
            json={"model": "test-model", "response": '{"supported": false}', "done": True},
        )
    )
    assert generate_scenario_script.main(["Unsupported goal"], conn=NeverTouchDbConn()) == 1  # type: ignore[arg-type]
    unsupported_captured = capsys.readouterr()
    assert unsupported_captured.out == ""
    assert "not supported" in unsupported_captured.err

    # 5. Unreachable PostgreSQL when --save is passed prints an error and exits with code 1.
    install_ollama_handler(valid_ollama_handler)
    monkeypatch.setattr(
        generate_scenario_script,
        "prepare_database",
        lambda _url: (_ for _ in ()).throw(psycopg.OperationalError("connection refused")),
    )
    assert generate_scenario_script.main([goal, "--save"]) == 1
    db_captured = capsys.readouterr()
    assert db_captured.out == ""
    assert "error: could not reach PostgreSQL: connection refused" in db_captured.err


def test_scenario_steps_and_pass_checks_validate_and_round_trip(example_data):
    """AC1 & AC3: steps with an exit code, output text and a time limit validate and read back; no steps still works."""
    data = copy.deepcopy(example_data)
    data["test_cases"][0]["steps"] = [
        {
            "action_type": "CLI_COMMAND",
            "command": "sshd -T | grep -i '^passwordauthentication'",
            "expected_exit_code": 0,
            "expected_output": "passwordauthentication no",
            "timeout_seconds": 10,
        },
        {
            "action_type": "CLI_COMMAND",
            "command": "grep -i '^profile=' /etc/ocmer/config/target.conf",
            "expected_exit_code": 0,
            "expected_output": "profile=baseline",
        },
        {
            "action_type": "CLI_COMMAND",
            "command": "test -e /etc/shadow-",
            "expected_exit_code": 1,
        },
    ]
    # Leave test_cases[1] without steps to verify mixed step/no-step test cases (AC3).
    data["test_cases"][1].pop("steps", None)

    validated = validate_scenario(data)
    assert validated.model_dump(exclude_none=True) == data
    assert validated.model_dump() == data
    assert len(validated.test_cases[0].steps) == 3
    assert validated.test_cases[0].steps[0].expected_output == "passwordauthentication no"
    assert validated.test_cases[0].steps[0].timeout_seconds == 10
    assert validated.test_cases[0].steps[1].expected_exit_code == 0
    assert validated.test_cases[0].steps[1].expected_output == "profile=baseline"
    assert validated.test_cases[0].steps[2].expected_exit_code == 1
    assert validated.test_cases[0].steps[2].expected_output is None
    assert validated.test_cases[1].steps is None


def test_step_passes_on_its_exit_code_and_then_its_output():
    """A step passes when its command exits with the expected code and, if it says, prints the expected text."""
    exit_code_only = Step(action_type="CLI_COMMAND", command="test -d /target-data", expected_exit_code=0)
    assert exit_code_only.passes(0, "")
    assert not exit_code_only.passes(1, "")

    with_output = Step(
        action_type="CLI_COMMAND",
        command="cat /etc/ocmer/config/target.conf",
        expected_exit_code=0,
        expected_output="profile=lab",
    )
    # Anywhere in the output, even on a line with a Windows line ending.
    assert with_output.passes(0, "# lab\r\nprofile=lab\r\nhostname=ocmer-lab-target\r\n")
    assert not with_output.passes(0, "profile=baseline\n")
    # Case matters, and the text isn't a pattern.
    assert not with_output.passes(0, "PROFILE=LAB\n")
    assert not Step(
        action_type="CLI_COMMAND", command="echo x", expected_exit_code=0, expected_output="profile=.*"
    ).passes(0, "profile=lab")
    # Right text, wrong exit code: a command that failed doesn't pass because of what it printed.
    assert not with_output.passes(2, "profile=lab\n")

    # A step can expect a command to fail, such as a file that mustn't exist.
    expects_failure = Step(action_type="CLI_COMMAND", command="test -e /root/.ssh/id_rsa", expected_exit_code=1)
    assert expects_failure.passes(1, "")
    assert not expects_failure.passes(0, "")


def test_step_time_limit_is_30_seconds_unless_the_step_says():
    step = Step(action_type="CLI_COMMAND", command="true", expected_exit_code=0)
    assert step.timeout_seconds is None
    assert step.time_limit_seconds == STEP_TIMEOUT_DEFAULT == 30
    assert Step(action_type="CLI_COMMAND", command="true", expected_exit_code=0, timeout_seconds=120).time_limit_seconds == 120


def _tool_step(**overrides):
    return {"action_type": "CLI_COMMAND", "command": "ping -c 1 -W 2 linux-target", "expected_exit_code": 0, **overrides}


def test_a_tool_image_and_steps_that_run_in_it_validate_and_read_back(example_data):
    """2.6.2 AC1: a scenario can name any Docker image as its tool, and say which steps run in it."""
    data = copy.deepcopy(example_data)
    data["environment_config"] = {"profile": "lab", "replicas": "2", "tool_image": "nicolaka/netshoot:v0.13"}
    data["test_cases"][0]["steps"] = [
        _tool_step(run_in="tool"),
        _tool_step(command="test -d /target-data", run_in="target"),
        _tool_step(command="true"),
    ]

    validated = validate_scenario(data)

    assert validated.model_dump() == data
    assert validated.tool_image == "nicolaka/netshoot:v0.13"
    assert [step.run_in for step in validated.test_cases[0].steps] == ["tool", "target", None]
    assert [step.runs_in_tool for step in validated.test_cases[0].steps] == [True, False, False]


def test_without_a_tool_image_every_step_runs_in_a_target(example_data):
    """2.6.2 AC3: a scenario that names no tool image has no tool, and its steps run in the target."""
    data = copy.deepcopy(example_data)
    data["environment_config"] = {"profile": "lab"}
    data["test_cases"][0]["steps"] = [_tool_step(), _tool_step(run_in="target")]

    validated = validate_scenario(data)

    assert validated.tool_image is None
    assert not any(step.runs_in_tool for step in validated.test_cases[0].steps)


def test_a_step_can_only_run_in_the_tool_when_the_scenario_has_one(example_data):
    """Each step that runs in the tool is named at its own run_in, so the form shows the problem on that step."""
    data = copy.deepcopy(example_data)
    data["environment_config"] = {"profile": "lab"}
    data["test_cases"][0]["steps"] = [_tool_step(run_in="tool"), _tool_step(), _tool_step(run_in="tool")]
    data["test_cases"][1]["steps"] = [_tool_step(run_in="tool")]

    with pytest.raises(ScenarioValidationError) as exc_info:
        validate_scenario(data)

    assert [(issue.path, issue.error_type) for issue in exc_info.value.errors] == [
        ("test_cases[0].steps[0].run_in", "tool_image_missing"),
        ("test_cases[0].steps[2].run_in", "tool_image_missing"),
        ("test_cases[1].steps[0].run_in", "tool_image_missing"),
    ]
    assert "needs a tool image" in exc_info.value.errors[0].message


@pytest.mark.parametrize(
    "tool_image",
    [
        "",
        " alpine",
        "alpine ",
        "Alpine:3.20",
        "alpine:",
        "-h",
        "--all-tags",
        "alpine;id",
        "alpine:3.20\n",
        "foo//bar",
        "alpine@sha256:abc",
        "x" * (TOOL_IMAGE_MAX + 1),
    ],
)
def test_a_tool_image_must_be_a_docker_image_name(example_data, tool_image):
    """Anything docker pull wouldn't take as an image is refused at the setting, before a run reaches Docker."""
    data = copy.deepcopy(example_data)
    data["environment_config"] = {"tool_image": tool_image}

    with pytest.raises(ScenarioValidationError) as exc_info:
        validate_scenario(data)

    assert [issue.path for issue in exc_info.value.errors] == ["environment_config.tool_image"]


@pytest.mark.parametrize(
    "tool_image",
    [
        "alpine",
        "alpine:3.20",
        "nicolaka/netshoot:v0.13",
        "ghcr.io/example/scanner:1.2.3",
        "localhost:5000/tools/scan",
        "registry.example.com:5000/team/scanner:1.2@sha256:" + "a" * 64,
        "ocmer-linux-target:latest",
    ],
)
def test_any_docker_image_name_is_allowed(example_data, tool_image):
    data = copy.deepcopy(example_data)
    data["environment_config"] = {"tool_image": tool_image}

    assert validate_scenario(data).tool_image == tool_image


@pytest.mark.parametrize("run_in", ["host", "Tool", "", None, 1])
def test_a_step_runs_in_the_target_or_the_tool_only(example_data, run_in):
    """Leaving run_in out means the target; a null, like any other optional field's, isn't a value."""
    data = copy.deepcopy(example_data)
    data["environment_config"] = {"tool_image": "alpine:3.20"}
    data["test_cases"][0]["steps"] = [_tool_step(run_in=run_in)]

    with pytest.raises(ScenarioValidationError) as exc_info:
        validate_scenario(data)

    # A null breaks two of the format file's rules (text, one of two values), each its own issue.
    assert {issue.path for issue in exc_info.value.errors} == {"test_cases[0].steps[0].run_in"}


def test_empty_steps_are_the_same_as_no_steps(example_data):
    data = copy.deepcopy(example_data)
    data["test_cases"][0]["steps"] = []

    validated = validate_scenario(data)
    assert validated.test_cases[0].steps is None
    assert "steps" not in validated.model_dump()["test_cases"][0]


@pytest.mark.parametrize(
    ("settings", "expected_path"),
    [
        ({"profile": "labs"}, "environment_config.profile"),
        ({"profile": "Lab"}, "environment_config.profile"),
        ({"profile": ""}, "environment_config.profile"),
        ({"replicas": "two"}, "environment_config.replicas"),
        ({"replicas": "0"}, "environment_config.replicas"),
        ({"replicas": "6"}, "environment_config.replicas"),
        ({"replicas": 2}, "environment_config.replicas"),
        ({"profile": "lab", "audit_logging": 5}, "environment_config.audit_logging"),
    ],
)
def test_profile_and_replicas_are_checked_when_the_scenario_is_saved(example_data, settings, expected_path):
    """An unknown profile, or replicas that aren't a whole number from 1 to 5, fail at their own setting."""
    data = copy.deepcopy(example_data)
    data["environment_config"] = settings

    with pytest.raises(ScenarioValidationError) as exc_info:
        validate_scenario(data)

    assert [issue.path for issue in exc_info.value.errors] == [expected_path]


def test_other_settings_stay_free_text(example_data):
    """Only profile and replicas have allowed values. Other names, even misspelled ones, are saved as text."""
    data = copy.deepcopy(example_data)
    data["environment_config"] = {"profile": "lab", "replicas": "5", "replica": "9", "profle": "x", "fail2ban": "on"}

    assert validate_scenario(data).environment_config == data["environment_config"]


@pytest.mark.parametrize(
    ("step_override", "expected_path"),
    [
        (
            {"command": "test -d /target-data", "expected_exit_code": 0},
            "test_cases[0].steps[0].action_type",
        ),
        (
            {"action_type": "UNKNOWN_STEP", "command": "test -d /target-data", "expected_exit_code": 0},
            "test_cases[0].steps[0].action_type",
        ),
        (
            {"action_type": "CLI_COMMAND", "expected_exit_code": 0},
            "test_cases[0].steps[0].command",
        ),
        (
            {"action_type": "CLI_COMMAND", "command": "", "expected_exit_code": 0},
            "test_cases[0].steps[0].command",
        ),
        (
            {"action_type": "CLI_COMMAND", "command": "   ", "expected_exit_code": 0},
            "test_cases[0].steps[0].command",
        ),
        (
            {"action_type": "CLI_COMMAND", "command": "x" * (STEP_COMMAND_MAX + 1), "expected_exit_code": 0},
            "test_cases[0].steps[0].command",
        ),
        (
            {"action_type": "CLI_COMMAND", "command": "true", "expected_exit_code": -1},
            "test_cases[0].steps[0].expected_exit_code",
        ),
        (
            {"action_type": "CLI_COMMAND", "command": "true", "expected_exit_code": 256},
            "test_cases[0].steps[0].expected_exit_code",
        ),
        (
            {"action_type": "CLI_COMMAND", "command": "true", "expected_exit_code": "0"},
            "test_cases[0].steps[0].expected_exit_code",
        ),
        (
            {"action_type": "CLI_COMMAND", "command": "true", "expected_exit_code": True},
            "test_cases[0].steps[0].expected_exit_code",
        ),
        (
            {"action_type": "CLI_COMMAND", "command": "echo hi", "expected_exit_code": 0, "expected_output": ""},
            "test_cases[0].steps[0].expected_output",
        ),
        (
            {"action_type": "CLI_COMMAND", "command": "echo hi", "expected_exit_code": 0, "expected_output": "   "},
            "test_cases[0].steps[0].expected_output",
        ),
        (
            {
                "action_type": "CLI_COMMAND",
                "command": "echo hi",
                "expected_exit_code": 0,
                "expected_output": "x" * (STEP_EXPECTED_OUTPUT_MAX + 1),
            },
            "test_cases[0].steps[0].expected_output",
        ),
        (
            {
                "action_type": "CLI_COMMAND",
                "command": "echo hi",
                "expected_exit_code": 0,
                "expected_output": "hi",
                "unknown_step_field": "extra",
            },
            "test_cases[0].steps[0].unknown_step_field",
        ),
        # Every step checks its exit code, so a step without one names that field.
        (
            {"action_type": "CLI_COMMAND", "command": "echo hi", "expected_output": "hi"},
            "test_cases[0].steps[0].expected_exit_code",
        ),
        (
            {"action_type": "CLI_COMMAND", "command": "echo hi", "expected_exit_code": None},
            "test_cases[0].steps[0].expected_exit_code",
        ),
        (
            {"action_type": "CLI_COMMAND", "command": "sleep 5", "expected_exit_code": 0, "timeout_seconds": 0},
            "test_cases[0].steps[0].timeout_seconds",
        ),
        (
            {"action_type": "CLI_COMMAND", "command": "sleep 5", "expected_exit_code": 0, "timeout_seconds": 601},
            "test_cases[0].steps[0].timeout_seconds",
        ),
        (
            {"action_type": "CLI_COMMAND", "command": "sleep 5", "expected_exit_code": 0, "timeout_seconds": "30"},
            "test_cases[0].steps[0].timeout_seconds",
        ),
        (
            {"action_type": "CLI_COMMAND", "command": "sleep 5", "expected_exit_code": 0, "timeout_seconds": 1.5},
            "test_cases[0].steps[0].timeout_seconds",
        ),
    ],
)
def test_invalid_step_names_its_field(example_data, step_override, expected_path):
    """AC2: when a step is invalid, the validation error names its field, and only that field."""
    data = copy.deepcopy(example_data)
    data["test_cases"][0]["steps"] = [step_override]

    with pytest.raises(ValidationError):
        Scenario.model_validate(data)
    with pytest.raises(ScenarioValidationError) as exc_info:
        validate_scenario(data)

    paths = [issue.path for issue in exc_info.value.errors]
    assert paths == [expected_path]
    assert expected_path in str(exc_info.value)




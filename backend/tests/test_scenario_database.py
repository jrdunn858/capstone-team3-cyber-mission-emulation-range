"""Saving scenario files into PostgreSQL and the table rules behind them (2.4.2, 2.4.3).

Needs a running PostgreSQL (see README). Skipped if it can't connect.
"""

import copy

import pytest
from psycopg import errors

from conftest import rejects
from ocmer.api.schemas.scenarios import Scenario
from ocmer.db.scenarios import UnknownTargetTemplate, load_scenario, save_scenario


def test_seed_adds_the_linux_basic_template(conn):
    row = conn.execute(
        "SELECT name, architecture_type FROM ocmer.target_templates WHERE template_key = 'linux-basic'"
    ).fetchone()
    assert row == ("Linux basic", "Docker_Sandbox")


def test_scenario_round_trips_through_the_database(conn, example_data):
    original = Scenario.model_validate(example_data)
    save_scenario(conn, original)
    loaded_by_id = load_scenario(conn, original.scenario_id)
    loaded_by_name = load_scenario(conn, original.scenario_name)
    assert loaded_by_id == original
    assert loaded_by_name == original
    # Same as the file, with optional fields left out the same way.
    assert loaded_by_id.model_dump(exclude_none=True) == example_data

    # Also round-trips when optional fields (description, vulnerability.id) are omitted.
    minimal_data = copy.deepcopy(example_data)
    minimal_data["scenario_id"] = "scn-minimal"
    minimal_data["scenario_name"] = "Minimal SSH Check"
    minimal_data.pop("description", None)
    minimal_data["vulnerability"].pop("id", None)
    minimal = Scenario.model_validate(minimal_data)
    save_scenario(conn, minimal)
    loaded_minimal = load_scenario(conn, minimal.scenario_id)
    assert loaded_minimal == minimal
    assert loaded_minimal.model_dump(exclude_none=True) == minimal_data


def test_scenario_is_split_across_the_spec_tables(conn, example_data):
    plan_id = save_scenario(conn, Scenario.model_validate(example_data))
    rows = conn.execute(
        """
        SELECT pc.test_case_key, pc.execution_order, tc.objective, c.settings ->> 'os_version'
        FROM ocmer.test_plans p
        JOIN ocmer.environment_configurations c ON c.config_id = p.config_id
        JOIN ocmer.test_plan_cases pc ON pc.plan_id = p.plan_id
        JOIN ocmer.test_cases tc ON tc.test_case_id = pc.test_case_id
        WHERE p.plan_id = %s
        ORDER BY pc.execution_order
        """,
        (plan_id,),
    ).fetchall()
    assert [(key, order) for key, order, _, _ in rows] == [("tc-01", 1), ("tc-02", 2)]
    assert rows[0][2] == example_data["test_cases"][0]["action"]
    assert rows[0][3] == "ubuntu-22.04"


def test_unknown_target_template_saves_nothing(conn, example_data):
    data = copy.deepcopy(example_data)
    data["target_template"] = "windows-nope"
    with pytest.raises(UnknownTargetTemplate):
        save_scenario(conn, Scenario.model_validate(data))
    assert conn.execute("SELECT count(*) FROM ocmer.test_plans").fetchone()[0] == 0


def test_saving_existing_scenario_updates_instead_of_duplicating(conn, example_data):
    original = Scenario.model_validate(example_data)
    first_plan_id = save_scenario(conn, original)

    updated_data = copy.deepcopy(example_data)
    updated_data["description"] = "Updated SSH verification scenario."
    updated_data["environment_config"] = {"os_version": "ubuntu-24.04", "ssh_password_auth": "no"}
    updated_data["vulnerability"] = {
        "id": "OCMER-SSH-002",
        "name": "SSH Hardened Authentication",
        "version": "2.0.0",
    }
    updated_data["test_cases"] = [
        {
            "test_case_id": "tc-01",
            "action": "Inspect /etc/ssh/sshd_config for PasswordAuthentication no",
            "expected_outcome": "PasswordAuthentication is set to no",
        },
        {
            "test_case_id": "tc-02",
            "action": "Attempt password login over port 22",
            "expected_outcome": "Password login is rejected",
        },
        {
            "test_case_id": "tc-03",
            "action": "Verify key-based authentication remains available",
            "expected_outcome": "PubkeyAuthentication is enabled",
        },
    ]
    updated = Scenario.model_validate(updated_data)
    second_plan_id = save_scenario(conn, updated)

    assert second_plan_id == first_plan_id
    assert conn.execute("SELECT count(*) FROM ocmer.test_plans").fetchone()[0] == 1
    assert conn.execute("SELECT count(*) FROM ocmer.environment_configurations").fetchone()[0] == 1
    assert conn.execute("SELECT count(*) FROM ocmer.test_cases").fetchone()[0] == 3
    assert conn.execute("SELECT count(*) FROM ocmer.test_plan_cases").fetchone()[0] == 3

    loaded = load_scenario(conn, updated.scenario_id)
    assert loaded == updated
    assert loaded.model_dump(exclude_none=True) == updated_data


def test_saving_scenario_with_existing_name_updates_in_place(conn, example_data):
    first_plan_id = save_scenario(conn, Scenario.model_validate(example_data))

    same_name_data = copy.deepcopy(example_data)
    same_name_data["scenario_id"] = "scn-ssh-password-auth-v2"
    same_name_data["description"] = "Updated under the same scenario_name."
    same_name_data["test_cases"] = [same_name_data["test_cases"][0]]
    updated = Scenario.model_validate(same_name_data)

    second_plan_id = save_scenario(conn, updated)
    assert second_plan_id == first_plan_id
    assert conn.execute("SELECT count(*) FROM ocmer.test_plans").fetchone()[0] == 1
    assert conn.execute("SELECT count(*) FROM ocmer.environment_configurations").fetchone()[0] == 1
    assert conn.execute("SELECT count(*) FROM ocmer.test_cases").fetchone()[0] == 1

    assert load_scenario(conn, updated.scenario_name) == updated
    assert load_scenario(conn, updated.scenario_id) == updated


def test_two_scenarios_can_both_use_tc_01(conn, example_data):
    save_scenario(conn, Scenario.model_validate(example_data))
    other = copy.deepcopy(example_data)
    other["scenario_id"] = "scn-other"
    other["scenario_name"] = "Other SSH Password Authentication Check"
    save_scenario(conn, Scenario.model_validate(other))
    count = conn.execute("SELECT count(*) FROM ocmer.test_plan_cases WHERE test_case_key = 'tc-01'").fetchone()[0]
    assert count == 2


def test_database_rejects_duplicate_test_case_key_in_one_plan(conn, example_data):
    # Backs up the Pydantic check (2.1.2) in case something writes to the table directly.
    plan_id = save_scenario(conn, Scenario.model_validate(example_data))
    extra_case = conn.execute(
        "INSERT INTO ocmer.test_cases (name, objective) VALUES ('x', 'x') RETURNING test_case_id"
    ).fetchone()[0]
    rejects(
        conn,
        "INSERT INTO ocmer.test_plan_cases (plan_id, test_case_id, test_case_key, execution_order)"
        " VALUES (%s, %s, 'tc-01', 9)",
        (plan_id, extra_case),
        errors.UniqueViolation,
    )


def test_cli_load_scenario_saves_valid_file_and_rejects_invalid_file(
    conn, example_data, tmp_path, capsys
):
    import json
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from scripts.load_scenario import main as load_main

    valid_path = tmp_path / "valid.scenario.json"
    valid_path.write_text(json.dumps(example_data), encoding="utf-8")

    assert load_main([str(valid_path)], conn=conn) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["loaded"] is True
    assert out["saved"] is True
    assert out["plan_id"]
    assert load_scenario(conn, example_data["scenario_id"]) == Scenario.model_validate(example_data)

    # Loading the same valid scenario file a second time still confirms it is loaded.
    assert load_main([str(valid_path)], conn=conn) == 0
    repeat_out = json.loads(capsys.readouterr().out)
    assert repeat_out["loaded"] is True
    assert repeat_out["plan_id"] == out["plan_id"]

    # Loading an invalid scenario file shows the validation error, exits non-zero, and writes nothing new.
    invalid_path = tmp_path / "invalid.scenario.json"
    bad = copy.deepcopy(example_data)
    bad["scenario_id"] = "scn-invalid-cli"
    del bad["vulnerability"]
    invalid_path.write_text(json.dumps(bad), encoding="utf-8")

    assert load_main([str(invalid_path)], conn=conn) == 1
    err = capsys.readouterr().err
    assert "vulnerability" in err
    assert load_scenario(conn, "scn-invalid-cli") is None


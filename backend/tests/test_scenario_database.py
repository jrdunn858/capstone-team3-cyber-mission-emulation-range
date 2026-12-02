"""Saving scenario files into PostgreSQL and the table rules behind them (2.4.2, 2.4.3).

Needs a running PostgreSQL (see README). Skipped if it can't connect.
"""

import copy

import pytest
import psycopg
from psycopg import errors

from conftest import rejects
from ocmer.api.schemas.saved_scenarios import ScenarioSummary
from ocmer.api.schemas.scenarios import Scenario
from ocmer.db.approvals import PlanAlreadyDecided, decide_plan
from ocmer.db.runs import PlanNotApproved, create_run, run_scenario
from ocmer.db.scenarios import (
    ScenarioAlreadyExists,
    UnknownTargetTemplate,
    list_saved_scenarios,
    list_scenarios,
    load_scenario,
    save_scenario,
)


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
    second_plan_id = save_scenario(conn, updated, update_existing=True)

    assert second_plan_id == first_plan_id
    assert conn.execute("SELECT count(*) FROM ocmer.test_plans").fetchone()[0] == 1
    assert conn.execute("SELECT count(*) FROM ocmer.environment_configurations").fetchone()[0] == 1
    assert conn.execute("SELECT count(*) FROM ocmer.test_cases").fetchone()[0] == 3
    assert conn.execute("SELECT count(*) FROM ocmer.test_plan_cases").fetchone()[0] == 3

    loaded = load_scenario(conn, updated.scenario_id)
    assert loaded == updated
    assert loaded.model_dump(exclude_none=True) == updated_data


def test_saving_the_same_scenario_twice_is_rejected(conn, example_data):
    scenario = Scenario.model_validate(example_data)
    save_scenario(conn, scenario)
    with pytest.raises(ScenarioAlreadyExists):
        save_scenario(conn, scenario)
    # The failed second save didn't leave an extra configuration behind.
    assert conn.execute("SELECT count(*) FROM ocmer.environment_configurations").fetchone()[0] == 1


def test_a_name_used_by_another_scenario_is_refused_and_nothing_changes(conn, example_data):
    save_scenario(conn, example_data)
    other = {**copy.deepcopy(example_data), "scenario_id": "scn-other"}
    for update_existing in (False, True):
        with pytest.raises(ScenarioAlreadyExists, match="already used by"):
            save_scenario(conn, other, update_existing=update_existing)
    assert load_scenario(conn, "scn-other") is None
    assert load_scenario(conn, example_data["scenario_id"]) == Scenario.model_validate(example_data)


def _changed(example_data):
    changed = copy.deepcopy(example_data)
    changed["test_cases"][0]["action"] = "A changed action"
    return changed


def _approval(conn, scenario_id):
    return conn.execute(
        "SELECT approval_status, approval_decided_by FROM ocmer.test_plans WHERE scenario_key = %s", (scenario_id,)
    ).fetchone()


def test_an_approved_draft_needs_approval_again_when_it_changes(conn, example_data):
    plan_id = save_scenario(conn, example_data, approval_status="pending_approval")
    decide_plan(conn, example_data["scenario_id"], "approved", "reviewer")
    save_scenario(conn, _changed(example_data), approval_status="pending_approval", update_existing=True)
    assert _approval(conn, example_data["scenario_id"]) == ("pending_approval", None)
    with pytest.raises(PlanNotApproved):
        create_run(conn, plan_id)


def test_a_person_saving_over_a_draft_does_not_approve_it(conn, example_data):
    save_scenario(conn, example_data, approval_status="pending_approval")
    save_scenario(conn, _changed(example_data), update_existing=True)
    assert _approval(conn, example_data["scenario_id"]) == ("pending_approval", None)


def test_a_person_editing_an_approved_scenario_keeps_it_approved_without_the_old_decision(conn, example_data):
    save_scenario(conn, example_data, approval_status="pending_approval")
    decide_plan(conn, example_data["scenario_id"], "approved", "reviewer")
    save_scenario(conn, _changed(example_data), update_existing=True)
    assert _approval(conn, example_data["scenario_id"]) == ("approved", None)


def test_a_rejected_scenario_cannot_be_changed(conn, example_data):
    save_scenario(conn, example_data, approval_status="pending_approval")
    decide_plan(conn, example_data["scenario_id"], "rejected", "reviewer", "Out of scope")
    with pytest.raises(PlanAlreadyDecided):
        save_scenario(conn, _changed(example_data), update_existing=True)
    assert load_scenario(conn, example_data["scenario_id"]) == Scenario.model_validate(example_data)


def test_updating_a_scenario_keeps_its_runs_as_they_were(conn, example_data):
    plan_id = save_scenario(conn, example_data)
    run = create_run(conn, plan_id)
    assert save_scenario(conn, _changed(example_data), update_existing=True) == plan_id
    action = conn.execute(
        "SELECT action FROM ocmer.execution_test_results r JOIN ocmer.scenario_executions e USING (execution_id)"
        " WHERE e.run_key = %s AND r.test_case_key = 'tc-01'",
        (run.run_key,),
    ).fetchone()[0]
    assert action == example_data["test_cases"][0]["action"]


def test_list_scenarios_returns_every_saved_scenario_oldest_first(conn, example_data):
    other = {**copy.deepcopy(example_data), "scenario_id": "scn-other", "scenario_name": "Another name"}
    save_scenario(conn, example_data)
    save_scenario(conn, other)
    # Saved in one transaction, so they share a created_at and the scenario_id breaks the tie.
    assert [scenario.scenario_id for scenario in list_scenarios(conn)] == sorted(
        [example_data["scenario_id"], "scn-other"]
    )


def test_list_saved_scenarios_returns_name_template_and_approval_status(conn, example_data):
    assert list_saved_scenarios(conn) == []

    approved = {**copy.deepcopy(example_data), "scenario_id": "scn-01-approved", "scenario_name": "Approved Scenario"}
    pending = {**copy.deepcopy(example_data), "scenario_id": "scn-02-pending", "scenario_name": "Pending Scenario"}
    rejected = {**copy.deepcopy(example_data), "scenario_id": "scn-03-rejected", "scenario_name": "Rejected Scenario"}

    save_scenario(conn, approved)
    save_scenario(conn, pending, approval_status="pending_approval")
    save_scenario(conn, rejected, approval_status="pending_approval")
    decide_plan(conn, "scn-03-rejected", "rejected", "reviewer", "Out of scope")

    assert list_saved_scenarios(conn) == [
        ScenarioSummary(
            scenario_id="scn-01-approved",
            scenario_name="Approved Scenario",
            target_template=example_data["target_template"],
            approval_status="approved",
            run_count=0,
        ),
        ScenarioSummary(
            scenario_id="scn-02-pending",
            scenario_name="Pending Scenario",
            target_template=example_data["target_template"],
            approval_status="pending_approval",
            run_count=0,
        ),
        ScenarioSummary(
            scenario_id="scn-03-rejected",
            scenario_name="Rejected Scenario",
            target_template=example_data["target_template"],
            approval_status="rejected",
            run_count=0,
        ),
    ]


def test_list_saved_scenarios_counts_runs_and_filters_by_approval_status(conn, example_data):
    run_twice = {**copy.deepcopy(example_data), "scenario_id": "scn-01-run-twice", "scenario_name": "Run twice"}
    draft = {**copy.deepcopy(example_data), "scenario_id": "scn-02-draft", "scenario_name": "Draft"}
    plan_id = save_scenario(conn, run_twice)
    save_scenario(conn, draft, approval_status="pending_approval")
    create_run(conn, plan_id, run_key="run-list-01")
    create_run(conn, plan_id, run_key="run-list-02")

    counts = {summary.scenario_id: summary.run_count for summary in list_saved_scenarios(conn)}
    assert counts == {"scn-01-run-twice": 2, "scn-02-draft": 0}

    assert [s.scenario_id for s in list_saved_scenarios(conn, "pending_approval")] == ["scn-02-draft"]
    assert [s.scenario_id for s in list_saved_scenarios(conn, "approved")] == ["scn-01-run-twice"]
    assert list_saved_scenarios(conn, "rejected") == []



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


def test_cli_load_scenario_updates_a_saved_scenario_and_reports_a_refusal(conn, example_data, tmp_path, capsys):
    import json
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from scripts.load_scenario import main as load_main

    def load(data):
        path = tmp_path / "scenario.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        return load_main([str(path)], conn=conn)

    plan_id = save_scenario(conn, example_data)
    assert load(_changed(example_data)) == 0
    assert json.loads(capsys.readouterr().out)["plan_id"] == plan_id
    assert load_scenario(conn, example_data["scenario_id"]) == Scenario.model_validate(_changed(example_data))

    # A name another scenario uses is refused, and so is changing a rejected scenario.
    assert load({**example_data, "scenario_id": "scn-other"}) == 1
    assert "already used by" in capsys.readouterr().err

    rejected = {**example_data, "scenario_id": "scn-rejected", "scenario_name": "A rejected scenario"}
    save_scenario(conn, rejected, approval_status="pending_approval")
    decide_plan(conn, "scn-rejected", "rejected", "reviewer", "Out of scope")
    assert load(rejected) == 1
    assert "was rejected" in capsys.readouterr().err


def test_cli_list_scenarios_shows_name_target_template_and_approval_status(conn, example_data, capsys):
    import json
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from scripts.list_scenarios import main as list_main

    assert list_main([], conn=conn) == 0
    empty_out = json.loads(capsys.readouterr().out)
    assert empty_out == {
        "scenarios": [],
        "count": 0,
        "message": "No saved scenarios found.",
    }

    approved = {**copy.deepcopy(example_data), "scenario_id": "scn-01-approved", "scenario_name": "Approved Scenario"}
    pending = {**copy.deepcopy(example_data), "scenario_id": "scn-02-pending", "scenario_name": "Pending Scenario"}
    rejected = {**copy.deepcopy(example_data), "scenario_id": "scn-03-rejected", "scenario_name": "Rejected Scenario"}

    save_scenario(conn, approved)
    save_scenario(conn, pending, approval_status="pending_approval")
    save_scenario(conn, rejected, approval_status="pending_approval")
    decide_plan(conn, "scn-03-rejected", "rejected", "reviewer", "Out of scope")

    assert list_main([], conn=conn) == 0
    out = json.loads(capsys.readouterr().out)
    assert out == {
        "scenarios": [
            {
                "scenario_id": "scn-01-approved",
                "scenario_name": "Approved Scenario",
                "target_template": example_data["target_template"],
                "approval_status": "approved",
                "run_count": 0,
            },
            {
                "scenario_id": "scn-02-pending",
                "scenario_name": "Pending Scenario",
                "target_template": example_data["target_template"],
                "approval_status": "pending_approval",
                "run_count": 0,
            },
            {
                "scenario_id": "scn-03-rejected",
                "scenario_name": "Rejected Scenario",
                "target_template": example_data["target_template"],
                "approval_status": "rejected",
                "run_count": 0,
            },
        ],
        "count": 3,
        "message": "3 saved scenario(s) found.",
    }


def test_cli_run_scenario_builds_test_plan_for_approved_and_refuses_unapproved(conn, example_data, capsys):
    import json
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from scripts.run_scenario import main as run_main

    class FakeLifecycle:
        def __init__(self):
            self.calls = []

        def create(
            self,
            range_id: str,
            profile: str = "baseline",
            replicas: int = 1,
            tool_image: str | None = None,
            target_type: str = "linux-basic",
        ):
            self.calls.append(("create", range_id, profile, replicas))
            return {"range_id": range_id, "status": "created", "profile": profile, "replicas": replicas}

        def start(self, range_id: str):
            self.calls.append(("start", range_id))
            return {"range_id": range_id, "status": "running"}

    approved = {
        **copy.deepcopy(example_data),
        "scenario_id": "scn-approved-run",
        "scenario_name": "Approved Run Scenario",
        "environment_config": {**example_data["environment_config"], "profile": "lab"},
    }
    pending = {
        **copy.deepcopy(example_data),
        "scenario_id": "scn-pending-run",
        "scenario_name": "Pending Run Scenario",
    }
    rejected = {
        **copy.deepcopy(example_data),
        "scenario_id": "scn-rejected-run",
        "scenario_name": "Rejected Run Scenario",
    }

    approved_plan_id = save_scenario(conn, approved)
    save_scenario(conn, pending, approval_status="pending_approval")
    save_scenario(conn, rejected, approval_status="pending_approval")
    decide_plan(conn, "scn-rejected-run", "rejected", "reviewer", "Not approved for range execution")

    # 1. Unapproved scenarios (pending_approval and rejected) are refused with no run record or lifecycle call.
    lifecycle = FakeLifecycle()
    with pytest.raises(PlanNotApproved, match="waiting for approval"):
        run_scenario(conn, "scn-pending-run", lifecycle=lifecycle)  # type: ignore[arg-type]
    with pytest.raises(PlanNotApproved, match="rejected"):
        run_scenario(conn, "scn-rejected-run", lifecycle=lifecycle)  # type: ignore[arg-type]

    assert run_main(["scn-pending-run"], conn=conn, lifecycle=lifecycle) == 1  # type: ignore[arg-type]
    assert "waiting for approval" in capsys.readouterr().err
    assert run_main(["scn-rejected-run"], conn=conn, lifecycle=lifecycle) == 1  # type: ignore[arg-type]
    assert "rejected" in capsys.readouterr().err
    assert lifecycle.calls == []
    assert conn.execute("SELECT count(*) FROM ocmer.scenario_executions").fetchone()[0] == 0

    # 2. Approved scenario creates a pending run record and hands the test plan to the lifecycle interface.
    assert (
        run_main(
            ["scn-approved-run", "--run-key", "run-20261107-150000-000001", "--replicas", "2"],
            conn=conn,
            lifecycle=lifecycle,  # type: ignore[arg-type]
        )
        == 0
    )
    out = json.loads(capsys.readouterr().out)
    assert out["run_key"] == "run-20261107-150000-000001"
    assert out["plan_id"] == approved_plan_id
    assert out["status"] == "pending"
    assert out["scenario_id"] == "scn-approved-run"
    assert out["profile"] == "lab"
    assert out["replicas"] == 2
    assert [tc["test_case_id"] for tc in out["test_cases"]] == ["tc-01", "tc-02"]
    assert out["environment"]["range_id"] == "run-20261107-150000-000001"
    assert out["environment"]["status"] == "created"
    assert lifecycle.calls == [("create", "run-20261107-150000-000001", "lab", 2)]

    row = conn.execute(
        "SELECT plan_id, status, scenario_title_snapshot, template_key_snapshot"
        " FROM ocmer.scenario_executions WHERE run_key = 'run-20261107-150000-000001'"
    ).fetchone()
    assert str(row[0]) == approved_plan_id
    assert row[1] == "pending"
    assert row[2] == "Approved Run Scenario"
    assert row[3] == "linux-basic"

    results = conn.execute(
        """
        SELECT r.test_case_key, r.execution_order, r.result
        FROM ocmer.execution_test_results r
        JOIN ocmer.scenario_executions e ON e.execution_id = r.execution_id
        WHERE e.run_key = 'run-20261107-150000-000001'
        ORDER BY r.execution_order
        """
    ).fetchall()
    assert results == [("tc-01", 1, "pending"), ("tc-02", 2, "pending")]

    # 3. Approving the pending plan with decide_plan allows it to be run and started via --start.
    decide_plan(conn, "scn-pending-run", "approved", "reviewer", "Reviewed and approved")
    assert (
        run_main(
            ["scn-pending-run", "--run-key", "run-20261107-150000-000002", "--start"],
            conn=conn,
            lifecycle=lifecycle,  # type: ignore[arg-type]
        )
        == 0
    )
    started_out = json.loads(capsys.readouterr().out)
    assert started_out["run_key"] == "run-20261107-150000-000002"
    assert started_out["environment"]["status"] == "running"
    assert lifecycle.calls[-2:] == [
        ("create", "run-20261107-150000-000002", "baseline", 1),
        ("start", "run-20261107-150000-000002"),
    ]


def test_cli_run_scenario_saves_the_run_before_provisioning(empty_database_url, example_data, capsys, monkeypatch):
    """The run is saved before its environment is provisioned, and a failed provisioning leaves it as error.

    The conn fixture keeps a whole test in one transaction, which hides when things are committed,
    so this runs the CLI on its own database the way the CLI is really used.
    """
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import scripts.run_scenario as run_scenario_script
    from ocmer.config import settings
    from ocmer.db.setup import prepare_database
    from ocmer.services.range_lifecycle import RangeOperationError

    prepare_database(empty_database_url)
    with psycopg.connect(empty_database_url) as setup:
        save_scenario(setup, example_data)
    monkeypatch.setattr(settings, "database_url", empty_database_url)
    scenario_id = example_data["scenario_id"]
    seen_during_create = []

    class WatchingLifecycle:
        """Checks, while the environment is created, what another connection such as the dashboard sees."""

        def __init__(self, fail=False):
            self.fail = fail

        def create(
            self,
            range_id: str,
            profile: str = "baseline",
            replicas: int = 1,
            tool_image: str | None = None,
            target_type: str = "linux-basic",
        ):
            with psycopg.connect(empty_database_url, autocommit=True) as other:
                seen_during_create.append(
                    other.execute(
                        "SELECT status FROM ocmer.scenario_executions WHERE run_key = %s", (range_id,)
                    ).fetchone()
                )
                # The plan isn't held locked meanwhile, so it can still be approved, rejected or updated.
                other.execute("SET lock_timeout = '2s'")
                other.execute(
                    "UPDATE ocmer.test_plans SET description = description WHERE scenario_key = %s",
                    (scenario_id,),
                )
            if self.fail:
                raise RangeOperationError("docker is unavailable")
            return {"range_id": range_id, "status": "created"}

        def start(self, range_id: str):
            return {"range_id": range_id, "status": "running"}

    assert run_scenario_script.main(
        [scenario_id, "--run-key", "run-20261108-010000-000001"], lifecycle=WatchingLifecycle()
    ) == 0
    assert run_scenario_script.main(
        [scenario_id, "--run-key", "run-20261108-010000-000002"], lifecycle=WatchingLifecycle(fail=True)
    ) == 1
    assert "docker is unavailable" in capsys.readouterr().err

    assert seen_during_create == [("pending",), ("pending",)]
    with psycopg.connect(empty_database_url) as check:
        runs = check.execute("SELECT run_key, status FROM ocmer.scenario_executions ORDER BY run_key").fetchall()
    assert runs == [("run-20261108-010000-000001", "pending"), ("run-20261108-010000-000002", "error")]


class _PausesAfterPlanRead:
    """A connection that runs something else right after its first read of a test plan."""

    def __init__(self, connection, meanwhile):
        self._connection = connection
        self._meanwhile = meanwhile

    def transaction(self):
        return self._connection.transaction()

    def execute(self, query, params=None):
        result = self._connection.execute(query, params)
        if self._meanwhile is not None and "FROM ocmer.test_plans" in query:
            meanwhile, self._meanwhile = self._meanwhile, None
            meanwhile()
        return result


@pytest.fixture
def committed(database_url):
    """Saves for real, so a second connection can see the rows, and removes them after the test."""
    saved = []

    def save(data, **kwargs):
        saved.append(data["scenario_id"])
        with psycopg.connect(database_url) as connection:
            return save_scenario(connection, data, **kwargs)

    yield save
    with psycopg.connect(database_url) as connection:
        plans = connection.execute(
            "SELECT plan_id, config_id FROM ocmer.test_plans WHERE scenario_key = ANY(%s)", (saved,)
        ).fetchall()
        for plan_id, config_id in plans:
            connection.execute(
                "DELETE FROM ocmer.test_cases WHERE test_case_id IN"
                " (SELECT test_case_id FROM ocmer.test_plan_cases WHERE plan_id = %s)",
                (plan_id,),
            )
            connection.execute("DELETE FROM ocmer.environment_configurations WHERE config_id = %s", (config_id,))


def test_create_run_holds_the_plan_until_the_run_is_saved(database_url, committed, example_data):
    plan_id = committed(example_data)

    def update_meanwhile():
        with psycopg.connect(database_url) as other:
            other.execute("SET lock_timeout = '200ms'")
            with pytest.raises(errors.LockNotAvailable):
                save_scenario(other, _changed(example_data), update_existing=True)

    with psycopg.connect(database_url) as connection:
        with connection.transaction():
            create_run(_PausesAfterPlanRead(connection, update_meanwhile), plan_id)
            raise psycopg.Rollback()


def test_saving_holds_the_plan_so_a_decision_cannot_slip_in(database_url, committed, example_data):
    committed(example_data, approval_status="pending_approval")

    def decide_meanwhile():
        with psycopg.connect(database_url) as other:
            other.execute("SET lock_timeout = '200ms'")
            with pytest.raises(errors.LockNotAvailable):
                decide_plan(other, example_data["scenario_id"], "rejected", "reviewer", "Out of scope")

    with psycopg.connect(database_url) as connection:
        save_scenario(_PausesAfterPlanRead(connection, decide_meanwhile), _changed(example_data), update_existing=True)


def test_a_simultaneous_first_save_gets_already_exists(database_url, committed, example_data):
    with psycopg.connect(database_url) as connection:
        with pytest.raises(ScenarioAlreadyExists):
            save_scenario(_PausesAfterPlanRead(connection, lambda: committed(example_data)), example_data)


def test_cli_generate_scenario_saves_candidate_and_creates_nothing_when_unavailable(
    conn, capsys, monkeypatch
):
    import json
    import sys
    from pathlib import Path

    import httpx

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from ocmer.api.routes import ollama
    from ocmer.services.scenario_generation import load_template_catalog
    from scripts.generate_scenario import main as generate_main

    catalog = load_template_catalog()
    template = catalog["templates"][0]
    goal = template["supported_goals"][0]
    candidate = copy.deepcopy(template["scenario"])
    candidate["scenario_id"] = "scn-ai-generated-db"
    candidate["scenario_name"] = "AI Generated Ubuntu Check"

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

    # 1. When the AI planner is unavailable, the CLI shows an error and no scenario is created in PostgreSQL.
    install_ollama_handler(
        lambda req: (_ for _ in ()).throw(httpx.ConnectError("Connection refused", request=req))
    )
    assert generate_main([goal], conn=conn) == 1
    unavailable_captured = capsys.readouterr()
    assert unavailable_captured.out == ""
    assert "Could not reach Ollama" in unavailable_captured.err
    assert conn.execute("SELECT count(*) FROM ocmer.test_plans").fetchone()[0] == 0

    # 2. When the AI planner returns a valid candidate, the CLI loads it and saves it as pending_approval.
    install_ollama_handler(
        lambda _req: httpx.Response(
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
    )
    assert generate_main([goal], conn=conn) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["loaded"] is True
    assert out["saved"] is True
    assert out["approval_status"] == "pending_approval"
    assert out["candidate"] == candidate
    assert load_scenario(conn, candidate["scenario_id"]) == Scenario.model_validate(candidate)
    assert _approval(conn, candidate["scenario_id"]) == ("pending_approval", None)


def test_scenario_steps_and_pass_checks_round_trip_and_update_in_database(conn, example_data):
    """AC1 & AC3: test case steps with an exit code, output text and a time limit save and load back identically."""
    from ocmer.api.schemas.scenarios import (
        STEP_ACTION_TYPE_MAX,
        STEP_COMMAND_MAX,
        STEP_EXPECTED_OUTPUT_MAX,
    )

    data = copy.deepcopy(example_data)
    data["scenario_id"] = "scn-steps-round-trip"
    data["scenario_name"] = "Scenario steps round-trip check"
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
            "command": "test -f /etc/ocmer/config/target.conf",
            "expected_exit_code": 0,
        },
    ]
    # test_cases[1] has no steps (AC3).
    data["test_cases"][1].pop("steps", None)

    original = Scenario.model_validate(data)
    plan_id = save_scenario(conn, original)
    loaded = load_scenario(conn, original.scenario_id)
    assert loaded == original
    assert loaded.model_dump(exclude_none=True) == data

    # Verify rows in ocmer.test_steps match the step order and columns.
    rows = conn.execute(
        """
        SELECT pc.test_case_key, ts.step_number, ts.action_type, ts.payload_template,
               ts.expected_status_code, ts.expected_output, ts.timeout_seconds
        FROM ocmer.test_plan_cases pc
        JOIN ocmer.test_steps ts ON ts.test_case_id = pc.test_case_id
        WHERE pc.plan_id = %s
        ORDER BY pc.execution_order, ts.step_number
        """,
        (plan_id,),
    ).fetchall()
    assert rows == [
        ("tc-01", 1, "CLI_COMMAND", "sshd -T | grep -i '^passwordauthentication'", 0, "passwordauthentication no", 10),
        ("tc-01", 2, "CLI_COMMAND", "grep -i '^profile=' /etc/ocmer/config/target.conf", 0, "profile=baseline", None),
        ("tc-01", 3, "CLI_COMMAND", "test -f /etc/ocmer/config/target.conf", 0, None, None),
    ]

    # Updating the scenario in place replaces the old test_steps rows via ON DELETE CASCADE.
    updated_data = copy.deepcopy(data)
    updated_data["test_cases"][0]["steps"] = [
        {
            "action_type": "CLI_COMMAND",
            "command": "cat /etc/ocmer/config/target.conf",
            "expected_exit_code": 0,
            "expected_output": "purpose=default-emulation-target",
        }
    ]
    save_scenario(conn, updated_data, update_existing=True)
    assert conn.execute("SELECT count(*) FROM ocmer.test_steps").fetchone()[0] == 1
    assert load_scenario(conn, original.scenario_id).model_dump(exclude_none=True) == updated_data

    # Verify column lengths in ocmer.test_steps match the format's maxLength constants (migration 0007).
    col_lengths = dict(
        conn.execute(
            """
            SELECT column_name, character_maximum_length
            FROM information_schema.columns
            WHERE table_schema = 'ocmer'
              AND table_name = 'test_steps'
              AND column_name IN ('action_type', 'payload_template', 'expected_output')
            """
        ).fetchall()
    )
    assert col_lengths == {
        "action_type": STEP_ACTION_TYPE_MAX,
        "payload_template": STEP_COMMAND_MAX,
        "expected_output": STEP_EXPECTED_OUTPUT_MAX,
    }

    # The table's own checks (0007 and 0008): a CLI_COMMAND step has a command and an exit code from 0 to
    # 255, texts aren't blank, and a time limit is 1 to 600 seconds.
    tc_id = conn.execute("SELECT test_case_id FROM ocmer.test_plan_cases WHERE plan_id = %s LIMIT 1", (plan_id,)).fetchone()[0]
    insert_step = (
        "INSERT INTO ocmer.test_steps"
        " (test_case_id, step_number, action_type, payload_template, expected_status_code, expected_output, timeout_seconds)"
        " VALUES (%s, 9, %s, %s, %s, %s, %s)"
    )
    for action_type, command, exit_code, output, timeout in [
        ("CLI_COMMAND", "echo no exit code", None, "no exit code", None),
        ("CLI_COMMAND", None, 0, None, None),
        ("CLI_COMMAND", "echo bad code", 256, None, None),
        ("CLI_COMMAND", "echo bad code", -1, None, None),
        ("CLI_COMMAND", "echo blank output", 0, "   ", None),
        ("CLI_COMMAND", "   ", 0, None, None),
        ("CLI_COMMAND", "sleep 1", 0, None, 0),
        ("CLI_COMMAND", "sleep 1", 0, None, 601),
    ]:
        rejects(conn, insert_step, (tc_id, action_type, command, exit_code, output, timeout), errors.CheckViolation)

    # The exit code range is for commands only: another kind of step can expect an HTTP status like 404.
    conn.execute(
        "INSERT INTO ocmer.test_steps (test_case_id, step_number, action_type, target_endpoint, expected_status_code)"
        " VALUES (%s, 9, 'HTTP_POST', '/login', 404)",
        (tc_id,),
    )


def test_where_each_step_runs_round_trips_and_is_checked_in_database(conn, example_data):
    """2.6.2: each step's run_in saves and loads back, one without it reads back without it, and the
    table refuses any other place (0009). The tool image is a setting, saved with the others."""
    data = copy.deepcopy(example_data)
    data["scenario_id"] = "scn-run-in-round-trip"
    data["scenario_name"] = "Where steps run round-trip check"
    data["environment_config"] = {"profile": "lab", "tool_image": "alpine:3.20"}
    data["test_cases"][0]["steps"] = [
        {"action_type": "CLI_COMMAND", "command": "ping -c 1 linux-target", "expected_exit_code": 0, "run_in": "tool"},
        {"action_type": "CLI_COMMAND", "command": "test -d /target-data", "expected_exit_code": 0, "run_in": "target"},
        {"action_type": "CLI_COMMAND", "command": "true", "expected_exit_code": 0},
    ]
    data["test_cases"][1].pop("steps", None)

    plan_id = save_scenario(conn, Scenario.model_validate(data))
    loaded = load_scenario(conn, data["scenario_id"])
    assert loaded.model_dump(exclude_none=True) == data
    assert loaded.tool_image == "alpine:3.20"

    rows = conn.execute(
        """
        SELECT ts.step_number, ts.run_in
        FROM ocmer.test_plan_cases pc
        JOIN ocmer.test_steps ts ON ts.test_case_id = pc.test_case_id
        WHERE pc.plan_id = %s
        ORDER BY pc.execution_order, ts.step_number
        """,
        (plan_id,),
    ).fetchall()
    assert rows == [(1, "tool"), (2, "target"), (3, None)]

    tc_id = conn.execute("SELECT test_case_id FROM ocmer.test_plan_cases WHERE plan_id = %s LIMIT 1", (plan_id,)).fetchone()[0]
    rejects(
        conn,
        "INSERT INTO ocmer.test_steps (test_case_id, step_number, action_type, payload_template, expected_status_code, run_in)"
        " VALUES (%s, 9, 'CLI_COMMAND', 'true', 0, %s)",
        (tc_id, "host"),
        errors.CheckViolation,
    )



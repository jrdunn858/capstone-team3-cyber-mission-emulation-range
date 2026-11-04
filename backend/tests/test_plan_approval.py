"""Approving or rejecting a saved scenario's plan, and running only approved plans (5.5.1).

Needs a running PostgreSQL (see README). Skipped if it can't connect.
"""

import shutil
import threading

import psycopg
import pytest

from conftest import rejects
from ocmer.api.schemas.scenarios import Scenario
from ocmer.db import migrate
from ocmer.db.approvals import PlanAlreadyDecided, PlanNotFound, decide_plan
from ocmer.db.runs import PlanNotApproved, create_run, create_run_for_scenario
from ocmer.db.scenarios import save_scenario
from ocmer.db.setup import prepare_database

SCENARIO_ID = "scn-ssh-password-auth-check"  # the example scenario's ID
MIGRATIONS_DIR = migrate.MIGRATIONS_DIR  # before any test points it somewhere else


@pytest.fixture
def draft(conn, example_data):
    """The example scenario saved as an AI draft waiting for approval. Returns its plan_id."""
    return save_scenario(conn, Scenario.model_validate(example_data), approval_status="pending_approval")


def approval(conn, scenario_id=SCENARIO_ID):
    return conn.execute(
        """
        SELECT approval_status, approval_decided_by, approval_reason, human_approved
        FROM ocmer.test_plans
        WHERE scenario_key = %s
        """,
        (scenario_id,),
    ).fetchone()


def run_count(conn):
    return conn.execute("SELECT count(*) FROM ocmer.scenario_executions").fetchone()[0]


def test_a_scenario_a_person_saves_is_approved_and_can_be_run(conn, example_data):
    plan_id = save_scenario(conn, Scenario.model_validate(example_data))

    assert approval(conn) == ("approved", None, None, True)
    assert create_run(conn, plan_id, run_key="run-0001").status == "pending"


def test_an_ai_draft_waits_for_approval_and_can_not_be_run(conn, draft):
    assert approval(conn) == ("pending_approval", None, None, False)
    with pytest.raises(PlanNotApproved, match=f"Scenario {SCENARIO_ID} is waiting for approval"):
        create_run(conn, draft, run_key="run-0001")
    assert run_count(conn) == 0


def test_an_approved_draft_records_who_and_when_and_can_be_run(conn, draft):
    decision = decide_plan(conn, SCENARIO_ID, "approved", "operator", "Test cases reviewed")

    assert decision.decided
    assert (decision.approval_status, decision.decided_by, decision.reason) == (
        "approved", "operator", "Test cases reviewed",
    )
    assert decision.decided_at is not None
    assert approval(conn) == ("approved", "operator", "Test cases reviewed", True)
    assert create_run(conn, draft, run_key="run-0001").status == "pending"


def test_a_rejected_plan_can_never_be_run(conn, draft, example_data):
    decide_plan(conn, SCENARIO_ID, "rejected", "operator", "Out of scope")

    assert approval(conn) == ("rejected", "operator", "Out of scope", False)
    with pytest.raises(PlanNotApproved, match=f"Scenario {SCENARIO_ID} is rejected"):
        create_run(conn, draft, run_key="run-0001")
    # Handing the scenario over again doesn't help: the saved plan's decision is the one that counts.
    with pytest.raises(PlanNotApproved):
        create_run_for_scenario(conn, example_data, run_key="run-0002")
    assert run_count(conn) == 0


def test_deciding_again_the_same_way_keeps_the_first_decision(conn, draft):
    first = decide_plan(conn, SCENARIO_ID, "rejected", "operator", "Out of scope")
    again = decide_plan(conn, SCENARIO_ID, "rejected", "someone else", "Another reason")

    assert not again.decided
    assert (again.decided_by, again.decided_at, again.reason) == (first.decided_by, first.decided_at, first.reason)


@pytest.mark.parametrize("first, then", [("approved", "rejected"), ("rejected", "approved")])
def test_a_decision_is_final(conn, draft, first, then):
    decide_plan(conn, SCENARIO_ID, first, "operator", "A reason")

    with pytest.raises(PlanAlreadyDecided, match=f"is {first}; only a scenario waiting for approval can be {then}"):
        decide_plan(conn, SCENARIO_ID, then, "operator", "A reason")
    assert approval(conn)[0] == first


def test_approving_a_scenario_a_person_saved_changes_nothing(conn, example_data):
    save_scenario(conn, Scenario.model_validate(example_data))

    decision = decide_plan(conn, SCENARIO_ID, "approved", "operator")

    assert not decision.decided
    assert (decision.approval_status, decision.decided_by, decision.decided_at) == ("approved", None, None)
    with pytest.raises(PlanAlreadyDecided):
        decide_plan(conn, SCENARIO_ID, "rejected", "operator", "Too late")


def test_an_unknown_scenario_can_not_be_decided(conn):
    with pytest.raises(PlanNotFound, match="Scenario scn-unknown not found"):
        decide_plan(conn, "scn-unknown", "approved", "operator")


def test_a_rejection_needs_a_reason(conn, draft):
    with pytest.raises(ValueError, match="needs a reason"):
        decide_plan(conn, SCENARIO_ID, "rejected", "operator")
    assert approval(conn)[0] == "pending_approval"


def test_only_approved_and_rejected_are_decisions(conn, draft):
    with pytest.raises(ValueError, match="decision must be one of"):
        decide_plan(conn, SCENARIO_ID, "pending_approval", "operator")


def test_a_scenario_is_saved_approved_or_waiting_never_rejected(conn, example_data):
    with pytest.raises(ValueError, match="approval_status must be one of"):
        save_scenario(conn, Scenario.model_validate(example_data), approval_status="rejected")
    assert approval(conn) is None


def test_the_database_keeps_each_decision_consistent(conn, draft):
    update = "UPDATE ocmer.test_plans SET {} WHERE scenario_key = %s"
    for change in [
        "approval_status = 'maybe'",
        # A rejection says who, when and why.
        "approval_status = 'rejected'",
        "approval_status = 'rejected', approval_decided_by = 'operator', approval_decided_at = now()",
        # A plan waiting for review has no decision yet.
        "approval_decided_by = 'operator', approval_decided_at = now()",
        # Who and when come together, and a reason only with them.
        "approval_status = 'approved', approval_decided_by = 'operator'",
        "approval_status = 'approved', approval_reason = 'A note'",
        # Neither can be blank.
        "approval_status = 'approved', approval_decided_by = ' ', approval_decided_at = now()",
        "approval_status = 'rejected', approval_decided_by = 'operator', approval_decided_at = now(),"
        " approval_reason = ' '",
    ]:
        rejects(conn, update.format(change), (SCENARIO_ID,))
    # human_approved follows approval_status, so it can't be set on its own.
    rejects(conn, update.format("human_approved = TRUE"), (SCENARIO_ID,), error=psycopg.errors.GeneratedAlways)


def test_two_people_deciding_at_once_get_one_decision(empty_database_url, example_data):
    """Each person has their own connection, so this uses a real database with committed rows."""
    prepare_database(empty_database_url)
    with psycopg.connect(empty_database_url) as setup:
        save_scenario(setup, Scenario.model_validate(example_data), approval_status="pending_approval")

    results = {}

    def reject(second):
        try:
            decide_plan(second, SCENARIO_ID, "rejected", "second", "A reason")
        except PlanAlreadyDecided as error:
            results["second"] = error

    with psycopg.connect(empty_database_url) as first, psycopg.connect(empty_database_url) as second:
        with first.transaction():
            decide_plan(first, SCENARIO_ID, "approved", "first")
            # The rejection waits for the approval to be saved, then sees it.
            waiting = threading.Thread(target=reject, args=(second,))
            waiting.start()
            waiting.join(timeout=1)
            assert waiting.is_alive()
        waiting.join(timeout=10)

        assert isinstance(results.get("second"), PlanAlreadyDecided)
        assert approval(second) == ("approved", "first", None, True)


def test_plans_saved_before_migration_0005_keep_whether_they_were_approved(empty_database_url, tmp_path, monkeypatch):
    # Set the database up as it was before 0005, with one plan approved and one not.
    for version, path in migrate.find_migrations():
        if version < "0005":
            shutil.copy(path, tmp_path / path.name)
    monkeypatch.setattr(migrate, "MIGRATIONS_DIR", tmp_path)
    prepare_database(empty_database_url)
    with psycopg.connect(empty_database_url) as conn:
        config_id = conn.execute(
            """
            INSERT INTO ocmer.environment_configurations (template_id, config_name)
            SELECT template_id, 'Old config' FROM ocmer.target_templates WHERE template_key = 'linux-basic'
            RETURNING config_id
            """
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO ocmer.test_plans (scenario_key, config_id, title, human_approved)"
            " VALUES ('scn-old-approved', %s, 'Old plan', TRUE), ('scn-old-unapproved', %s, 'Old plan', FALSE)",
            (config_id, config_id),
        )

    shutil.copy(MIGRATIONS_DIR / "0005_plan_approval.sql", tmp_path)
    prepare_database(empty_database_url)

    with psycopg.connect(empty_database_url) as conn:
        assert approval(conn, "scn-old-approved") == ("approved", None, None, True)
        assert approval(conn, "scn-old-unapproved") == ("pending_approval", None, None, False)

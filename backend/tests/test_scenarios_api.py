"""POST /api/scenarios, approving or rejecting a saved scenario's plan (5.5.1), and counting them (5.11.3).

Needs a running PostgreSQL (see README). Skipped if it can't connect.
"""

import json
import logging
from pathlib import Path

import psycopg
import pytest

from ocmer.api.app import app
from ocmer.api.deps import get_conn
from ocmer.api.schemas.saved_scenarios import ApprovalCounts, PlanDecision, SavedScenario, ScenarioInvalid
from ocmer.api.schemas.scenarios import Scenario
from ocmer.db.runs import PlanNotApproved, create_run
from ocmer.db.scenarios import save_scenario

INVALID_EXAMPLES = Path(__file__).resolve().parents[2] / "data" / "examples" / "invalid"
SCENARIO_ID = "scn-ssh-password-auth-check"  # the example scenario's ID


def saved_plan_id(conn, scenario_id=SCENARIO_ID):
    row = conn.execute("SELECT plan_id FROM ocmer.test_plans WHERE scenario_key = %s", (scenario_id,)).fetchone()
    return None if row is None else str(row[0])


def plan_count(conn):
    return conn.execute("SELECT count(*) FROM ocmer.test_plans").fetchone()[0]


@pytest.fixture
def draft(conn, example_data):
    """The example scenario saved as an AI draft waiting for approval."""
    save_scenario(conn, Scenario.model_validate(example_data), approval_status="pending_approval")
    return SCENARIO_ID


def reject(api_client, scenario_id, **body):
    return api_client.post(f"/api/scenarios/{scenario_id}/reject", json={"reason": "Out of scope", **body})


def test_a_valid_scenario_is_saved_approved_and_can_be_run(api_client, conn, example_data):
    response = api_client.post("/api/scenarios", json=example_data)

    assert response.status_code == 201
    SavedScenario.model_validate(response.json())
    assert response.json() == {
        "scenario_id": SCENARIO_ID,
        "scenario_name": example_data["scenario_name"],
        "approval_status": "approved",
    }
    assert create_run(conn, saved_plan_id(conn), run_key="run-0001").status == "pending"


@pytest.mark.parametrize(
    "file_name, fields",
    [
        ("bad-id-pattern.json", ["scenario_id", "test_cases[0].test_case_id"]),
        ("blank-fields.json", ["scenario_name", "test_cases[0].action"]),
        ("duplicate-test-case-id.json", ["test_cases"]),
        ("empty-test-cases.json", ["test_cases"]),
        ("missing-required-fields.json", ["vulnerability", "environment_config"]),
        ("unknown-extra-field.json", ["test_cases[0].expected_outcom"]),
        ("wrong-format-version.json", ["scenario_format_version"]),
    ],
)
def test_an_invalid_scenario_is_a_422_listing_each_invalid_field(api_client, conn, file_name, fields):
    scenario = json.loads((INVALID_EXAMPLES / file_name).read_text(encoding="utf-8"))

    response = api_client.post("/api/scenarios", json=scenario)

    assert response.status_code == 422
    body = response.json()
    ScenarioInvalid.model_validate(body)
    assert [error["path"] for error in body["errors"]] == fields
    assert all(error["message"] and error["type"] for error in body["errors"])
    # The dashboard shows "detail" as the error message, so it names every field too.
    assert body["detail"].startswith("Scenario validation failed")
    assert all(field in body["detail"] for field in fields)
    assert plan_count(conn) == 0


def test_an_unknown_target_template_is_a_422_naming_the_field(api_client, conn, example_data):
    response = api_client.post("/api/scenarios", json={**example_data, "target_template": "linux-unknown"})

    assert response.status_code == 422
    [error] = response.json()["errors"]
    assert (error["path"], error["type"]) == ("target_template", "unknown_target_template")
    assert "linux-unknown" in error["message"]
    assert plan_count(conn) == 0


@pytest.mark.parametrize("body", [["a list"], 42, "text that looks like a scenario"])
def test_a_body_that_is_not_a_json_object_is_a_422(api_client, conn, example_data, body):
    if body == "text that looks like a scenario":
        body = json.dumps(example_data)  # a string is never read as scenario JSON

    response = api_client.post("/api/scenarios", json=body)

    assert response.status_code == 422
    assert response.json()["errors"] == [
        {"path": "<root>", "message": "Scenario must be a JSON object.", "type": "model_type"}
    ]
    assert plan_count(conn) == 0


def test_a_body_that_is_not_json_gets_fastapis_own_422(api_client, conn):
    content = (INVALID_EXAMPLES / "malformed-json.json").read_bytes()

    response = api_client.post("/api/scenarios", content=content, headers={"Content-Type": "application/json"})

    assert response.status_code == 422
    assert response.json()["detail"][0]["type"] == "json_invalid"
    assert plan_count(conn) == 0


def test_saving_a_scenario_twice_is_a_409(api_client, conn, example_data):
    api_client.post("/api/scenarios", json=example_data)

    response = api_client.post("/api/scenarios", json=example_data)

    assert response.status_code == 409
    assert response.json() == {"detail": f"Scenario {SCENARIO_ID!r} is already saved"}
    assert plan_count(conn) == 1


def test_saving_over_a_scenario_waiting_for_approval_is_a_409_and_it_keeps_waiting(api_client, conn, example_data):
    save_scenario(conn, example_data, approval_status="pending_approval")

    response = api_client.post("/api/scenarios", json={**example_data, "description": "Changed."})

    assert response.status_code == 409
    saved = conn.execute("SELECT approval_status, description FROM ocmer.test_plans").fetchone()
    assert saved == ("pending_approval", example_data["description"])


def test_saving_a_name_another_scenario_uses_is_a_409(api_client, conn, example_data):
    api_client.post("/api/scenarios", json=example_data)

    response = api_client.post("/api/scenarios", json={**example_data, "scenario_id": "scn-other"})

    assert response.status_code == 409
    assert response.json() == {
        "detail": f"Scenario name {example_data['scenario_name']!r} is already used by {SCENARIO_ID!r}"
    }
    assert plan_count(conn) == 1


def test_validate_answers_an_invalid_scenario_the_same_way(api_client):
    scenario = json.loads((INVALID_EXAMPLES / "missing-required-fields.json").read_text(encoding="utf-8"))

    response = api_client.post("/api/scenarios/validate", json=scenario)

    assert response.status_code == 422
    ScenarioInvalid.model_validate(response.json())
    assert [error["path"] for error in response.json()["errors"]] == ["vulnerability", "environment_config"]


def test_approving_a_draft_records_who_and_when_and_it_can_be_run(api_client, conn, draft):
    conn.execute("SET TIME ZONE 'America/New_York'")  # the API's times are UTC whatever the database's are

    response = api_client.post(f"/api/scenarios/{draft}/approve")  # the body can be left out

    assert response.status_code == 200
    body = response.json()
    PlanDecision.model_validate(body)
    assert {key: body[key] for key in ("scenario_id", "approval_status", "decided_by", "reason")} == {
        "scenario_id": draft,
        "approval_status": "approved",
        "decided_by": "operator",
        "reason": None,
    }
    assert body["decided_at"].endswith("Z")
    assert create_run(conn, saved_plan_id(conn), run_key="run-0001").status == "pending"


def test_an_approval_can_name_who_approved_it_and_add_a_note(api_client, draft):
    response = api_client.post(
        f"/api/scenarios/{draft}/approve", json={"decided_by": "  reviewer-1 ", "reason": "Test cases reviewed"}
    )

    assert (response.json()["decided_by"], response.json()["reason"]) == ("reviewer-1", "Test cases reviewed")


def test_a_rejected_draft_can_never_be_run_and_the_rejection_is_logged(api_client, conn, draft, caplog):
    with caplog.at_level(logging.INFO, logger="uvicorn.error"):
        response = reject(api_client, draft)

    assert response.status_code == 200
    assert {key: response.json()[key] for key in ("approval_status", "decided_by", "reason")} == {
        "approval_status": "rejected",
        "decided_by": "operator",
        "reason": "Out of scope",
    }
    assert f"Scenario {draft} rejected by operator (Out of scope)" in caplog.messages
    with pytest.raises(PlanNotApproved):
        create_run(conn, saved_plan_id(conn), run_key="run-0001")


@pytest.mark.parametrize("body", [{}, {"reason": ""}, {"reason": "   "}])
def test_a_rejection_without_a_reason_is_a_422(api_client, conn, draft, body):
    response = api_client.post(f"/api/scenarios/{draft}/reject", json=body)

    assert response.status_code == 422
    assert conn.execute("SELECT approval_status FROM ocmer.test_plans").fetchone()[0] == "pending_approval"


def test_deciding_again_returns_the_first_decision(api_client, draft):
    first = reject(api_client, draft).json()

    again = reject(api_client, draft, reason="Another reason", decided_by="someone else")

    assert again.status_code == 200
    assert again.json() == first


@pytest.mark.parametrize("first, then", [("approve", "reject"), ("reject", "approve")])
def test_a_decision_can_not_be_reversed(api_client, draft, first, then):
    api_client.post(f"/api/scenarios/{draft}/{first}", json={"reason": "A reason"})

    response = api_client.post(f"/api/scenarios/{draft}/{then}", json={"reason": "A reason"})

    assert response.status_code == 409
    status = {"approve": "approved", "reject": "rejected"}
    assert response.json() == {
        "detail": f"Scenario {draft} is {status[first]}; only a scenario waiting for approval can be {status[then]}"
    }


def test_approving_a_scenario_a_person_saved_shows_it_had_no_review(api_client, example_data):
    api_client.post("/api/scenarios", json=example_data)

    response = api_client.post(f"/api/scenarios/{SCENARIO_ID}/approve")

    assert response.status_code == 200
    assert response.json() == {
        "scenario_id": SCENARIO_ID,
        "approval_status": "approved",
        "decided_by": None,
        "decided_at": None,
        "reason": None,
    }


@pytest.mark.parametrize("action", ["approve", "reject"])
def test_an_unknown_scenario_is_a_404(api_client, action):
    response = api_client.post(f"/api/scenarios/scn-unknown/{action}", json={"reason": "A reason"})

    assert response.status_code == 404
    assert response.json() == {"detail": "Scenario scn-unknown not found"}


def test_an_unreachable_database_is_a_503(api_client, example_data):
    def unreachable():
        raise psycopg.OperationalError("connection failed")

    app.dependency_overrides[get_conn] = unreachable  # the api_client fixture removes it afterwards

    response = api_client.post("/api/scenarios", json=example_data)

    assert response.status_code == 503
    assert response.json() == {"detail": "The database is not reachable."}


def save_as(conn, example_data, scenario_id, approval_status="approved"):
    fields = {"scenario_id": scenario_id, "scenario_name": f"Scenario {scenario_id}"}
    save_scenario(conn, Scenario.model_validate({**example_data, **fields}), approval_status=approval_status)


def test_approval_counts_are_all_zero_with_no_saved_scenarios(api_client):
    response = api_client.get("/api/scenarios/approval-counts")

    assert response.status_code == 200
    ApprovalCounts.model_validate(response.json())
    assert response.json() == {"approved": 0, "pending_approval": 0, "rejected": 0}


def test_approval_counts_include_a_status_no_scenario_has(api_client, conn, example_data):
    save_as(conn, example_data, "scn-a", "pending_approval")

    assert api_client.get("/api/scenarios/approval-counts").json() == {
        "approved": 0,
        "pending_approval": 1,
        "rejected": 0,
    }


def test_approval_counts_follow_each_scenarios_decision(api_client, conn, example_data):
    for scenario_id in ("scn-a", "scn-b"):
        save_as(conn, example_data, scenario_id)
    for scenario_id in ("scn-c", "scn-d", "scn-e"):
        save_as(conn, example_data, scenario_id, "pending_approval")
    assert api_client.get("/api/scenarios/approval-counts").json() == {
        "approved": 2,
        "pending_approval": 3,
        "rejected": 0,
    }

    api_client.post("/api/scenarios/scn-c/approve")
    reject(api_client, "scn-d")

    assert api_client.get("/api/scenarios/approval-counts").json() == {
        "approved": 3,
        "pending_approval": 1,
        "rejected": 1,
    }


def test_approval_counts_only_read(api_client, conn, example_data):
    save_as(conn, example_data, "scn-a", "pending_approval")

    for method in ("post", "put", "patch", "delete"):
        assert getattr(api_client, method)("/api/scenarios/approval-counts").status_code == 405
    api_client.get("/api/scenarios/approval-counts")

    assert api_client.post("/api/scenarios/scn-a/approve").json()["approval_status"] == "approved"


def test_approval_counts_answer_503_when_the_database_is_unreachable(api_client):
    def unreachable():
        raise psycopg.OperationalError("connection failed")

    app.dependency_overrides[get_conn] = unreachable  # the api_client fixture removes it afterwards

    response = api_client.get("/api/scenarios/approval-counts")

    assert response.status_code == 503
    assert response.json() == {"detail": "The database is not reachable."}

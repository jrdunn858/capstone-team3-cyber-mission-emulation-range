"""POST /api/scenarios, approving or rejecting a saved scenario's plan (5.5.1), counting them (5.11.3),
listing, reading and deleting them (5.5.5), and what the New scenario form relies on (5.5.2).

Needs a running PostgreSQL (see README). Skipped if it can't connect.
"""

import copy
import json
import logging
import re
from pathlib import Path

import psycopg
import pytest

from ocmer.api.app import app
from ocmer.api.deps import get_conn
from ocmer.api.schemas.saved_scenarios import (
    ApprovalCounts,
    PlanDecision,
    SavedScenario,
    SavedScenarioDetail,
    ScenarioInvalid,
    ScenarioSummary,
)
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


# What the dashboard's New scenario form (5.5.2) relies on: it shows each problem under the field its
# path names, it leaves out optional fields that are empty, and it shows the format's length limits.

SCHEMA = json.loads((Path(__file__).resolve().parents[2] / "data" / "scenario.schema.json").read_text(encoding="utf-8"))
VULNERABILITY = SCHEMA["properties"]["vulnerability"]["properties"]

# Each field with a length limit, by the path its errors name, with where it's saved: table, column
# and how much of the column something else takes. A scenario's configuration is saved as
# "<scenario_id> config", so the ID also has to fit in config_name with " config" after it.
LIMITED_FIELDS = {
    "scenario_id": (
        SCHEMA["properties"]["scenario_id"],
        [("test_plans", "scenario_key", 0), ("environment_configurations", "config_name", len(" config"))],
    ),
    "scenario_name": (SCHEMA["properties"]["scenario_name"], [("test_plans", "title", 0)]),
    "vulnerability.id": (VULNERABILITY["id"], [("test_plans", "vulnerability_code", 0)]),
    "vulnerability.name": (VULNERABILITY["name"], [("test_plans", "vulnerability_name", 0)]),
    "vulnerability.version": (VULNERABILITY["version"], [("test_plans", "vulnerability_version", 0)]),
    "test_cases[0].test_case_id": (
        SCHEMA["$defs"]["test_case"]["properties"]["test_case_id"],
        [("test_plan_cases", "test_case_key", 0), ("test_cases", "name", 0)],
    ),
    "test_cases[0].steps[0].command": (
        SCHEMA["$defs"]["test_step"]["properties"]["command"],
        [("test_steps", "payload_template", 0)],
    ),
    "test_cases[0].steps[0].expected_output": (
        SCHEMA["$defs"]["test_step"]["properties"]["expected_output"],
        [("test_steps", "expected_output", 0)],
    ),
}


def with_steps(example_data):
    """The example scenario with steps on its first test case (2.6.1). The second has none."""
    scenario = copy.deepcopy(example_data)
    scenario["test_cases"][0]["steps"] = [
        {
            "action_type": "CLI_COMMAND",
            "command": "cat /etc/ocmer/config/target.conf",
            "expected_exit_code": 0,
            "expected_output": "profile=lab",
            "timeout_seconds": 10,
        },
        {"action_type": "CLI_COMMAND", "command": "test -e /root/.ssh/id_rsa", "expected_exit_code": 1},
    ]
    return scenario


def set_field(scenario, path, value):
    """Set the field that an error path such as test_cases[0].test_case_id names."""
    keys = [int(part[1:-1]) if part.startswith("[") else part for part in re.findall(r"\[\d+\]|\w+", path)]
    target = scenario
    for key in keys[:-1]:
        target = target[key]
    target[keys[-1]] = value


def test_each_length_limit_is_what_its_database_columns_hold(conn):
    for path, (field, columns) in LIMITED_FIELDS.items():
        room = min(
            conn.execute(
                "SELECT character_maximum_length FROM information_schema.columns"
                " WHERE table_schema = 'ocmer' AND table_name = %s AND column_name = %s",
                (table, column),
            ).fetchone()[0]
            - taken
            for table, column, taken in columns
        )
        assert field["maxLength"] == room, path


def test_a_scenario_with_every_field_at_its_length_limit_is_saved_whole(api_client, conn, example_data):
    scenario = with_steps(example_data)
    for path, (field, _) in LIMITED_FIELDS.items():
        set_field(scenario, path, "a" * field["maxLength"])

    response = api_client.post("/api/scenarios", json=scenario)

    assert response.status_code == 201
    assert api_client.get(f"/api/scenarios/{scenario['scenario_id']}").json()["scenario"] == scenario


@pytest.mark.parametrize("path", list(LIMITED_FIELDS))
def test_a_field_over_its_length_limit_is_a_422_at_that_field(api_client, conn, example_data, path):
    scenario = with_steps(example_data)
    set_field(scenario, path, "a" * (LIMITED_FIELDS[path][0]["maxLength"] + 1))

    response = api_client.post("/api/scenarios", json=scenario)

    assert response.status_code == 422
    assert [(error["path"], error["type"]) for error in response.json()["errors"]] == [(path, "string_too_long")]
    assert plan_count(conn) == 0


def test_each_field_the_form_shows_reports_its_problem_at_that_fields_path(api_client, conn, example_data):
    scenario = {
        **example_data,
        "scenario_id": "has spaces",
        "scenario_name": "   ",
        "target_template": "",
        "vulnerability": {"id": "", "name": "", "version": " "},
        "test_cases": [{"test_case_id": "-tc", "action": "", "expected_outcome": " "}],
    }

    response = api_client.post("/api/scenarios", json=scenario)

    assert response.status_code == 422
    assert sorted(error["path"] for error in response.json()["errors"]) == [
        "scenario_id",
        "scenario_name",
        "target_template",
        "test_cases[0].action",
        "test_cases[0].expected_outcome",
        "test_cases[0].test_case_id",
        "vulnerability.id",
        "vulnerability.name",
        "vulnerability.version",
    ]
    assert plan_count(conn) == 0


def test_a_settings_value_that_is_not_text_is_reported_at_its_name(api_client, conn, example_data):
    response = api_client.post("/api/scenarios", json={**example_data, "environment_config": {"audit_logging": 2}})

    assert response.status_code == 422
    assert [error["path"] for error in response.json()["errors"]] == ["environment_config.audit_logging"]


def test_a_scenario_with_steps_reads_back_with_the_same_steps(api_client, conn, example_data):
    """2.6.1's AC1 and AC3 through the API: steps come back as they were sent, and no steps stays none."""
    scenario = with_steps(example_data)
    scenario["environment_config"] = {"profile": "lab", "replicas": "5", "audit_logging": "enabled"}

    response = api_client.post("/api/scenarios", json=scenario)

    assert response.status_code == 201
    saved = api_client.get(f"/api/scenarios/{scenario['scenario_id']}").json()["scenario"]
    assert saved == scenario
    assert "steps" not in saved["test_cases"][1]


@pytest.mark.parametrize(
    ("change", "path"),
    [
        (lambda s: s["test_cases"][0]["steps"][1].pop("expected_exit_code"), "test_cases[0].steps[1].expected_exit_code"),
        (lambda s: s["test_cases"][0]["steps"][0].update(expected_exit_code=256), "test_cases[0].steps[0].expected_exit_code"),
        (lambda s: s["test_cases"][0]["steps"][0].update(timeout_seconds=601), "test_cases[0].steps[0].timeout_seconds"),
        (lambda s: s["test_cases"][0]["steps"][0].update(action_type="SHELL"), "test_cases[0].steps[0].action_type"),
        (lambda s: s["test_cases"][0]["steps"][0].update(command="   "), "test_cases[0].steps[0].command"),
        (lambda s: s["environment_config"].update(profile="labs"), "environment_config.profile"),
        (lambda s: s["environment_config"].update(replicas="6"), "environment_config.replicas"),
        (lambda s: s["environment_config"].update(replicas="two"), "environment_config.replicas"),
    ],
)
def test_a_bad_step_or_run_setting_is_a_422_at_its_field(api_client, conn, example_data, change, path):
    """2.6.1's AC2: the error names the step's field, or the setting, and nothing is saved."""
    scenario = with_steps(example_data)
    change(scenario)

    response = api_client.post("/api/scenarios", json=scenario)

    assert response.status_code == 422
    assert [error["path"] for error in response.json()["errors"]] == [path]
    assert plan_count(conn) == 0


@pytest.mark.parametrize(
    ("path", "empty"), [("description", None), ("vulnerability.id", None), ("vulnerability.id", "")]
)
def test_an_optional_field_that_is_empty_is_refused_so_the_form_leaves_it_out(
    api_client, conn, example_data, path, empty
):
    scenario = copy.deepcopy(example_data)
    set_field(scenario, path, empty)

    response = api_client.post("/api/scenarios", json=scenario)

    assert response.status_code == 422
    assert [error["path"] for error in response.json()["errors"]] == [path]
    holder, name = (scenario, "description") if path == "description" else (scenario["vulnerability"], "id")
    del holder[name]
    assert api_client.post("/api/scenarios", json=scenario).status_code == 201


@pytest.mark.parametrize("scenario_id", ["new", "New", "schema", "SCHEMA", "approval-counts"])
def test_an_id_that_names_a_page_is_a_422_and_nothing_is_saved(api_client, conn, example_data, scenario_id):
    response = api_client.post("/api/scenarios", json={**example_data, "scenario_id": scenario_id})

    assert response.status_code == 422
    [error] = response.json()["errors"]
    assert (error["path"], error["type"]) == ("scenario_id", "reserved_scenario_id")
    assert repr(scenario_id) in error["message"]
    assert plan_count(conn) == 0


@pytest.mark.parametrize("scenario_id", ["new-ssh-check", "schema-v2", "approval-counts-2"])
def test_an_id_that_only_starts_like_a_page_name_is_saved(api_client, conn, example_data, scenario_id):
    response = api_client.post("/api/scenarios", json={**example_data, "scenario_id": scenario_id})

    assert response.status_code == 201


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

    for method in ("post", "put", "patch"):
        assert getattr(api_client, method)("/api/scenarios/approval-counts").status_code == 405
    # DELETE /api/scenarios/{scenario_id} (5.5.5) reads the path as a scenario ID, and no scenario has it.
    assert api_client.delete("/api/scenarios/approval-counts").status_code == 404
    api_client.get("/api/scenarios/approval-counts")

    assert api_client.post("/api/scenarios/scn-a/approve").json()["approval_status"] == "approved"


def test_approval_counts_answer_503_when_the_database_is_unreachable(api_client):
    def unreachable():
        raise psycopg.OperationalError("connection failed")

    app.dependency_overrides[get_conn] = unreachable  # the api_client fixture removes it afterwards

    response = api_client.get("/api/scenarios/approval-counts")

    assert response.status_code == 503
    assert response.json() == {"detail": "The database is not reachable."}


# Listing, reading and deleting saved scenarios (5.5.5)


def summary(example_data, scenario_id, approval_status, run_count):
    """The list entry save_as saves for this scenario_id."""
    return ScenarioSummary(
        scenario_id=scenario_id,
        scenario_name=f"Scenario {scenario_id}",
        target_template=example_data["target_template"],
        approval_status=approval_status,
        run_count=run_count,
    )


def test_the_list_shows_each_scenarios_template_approval_status_and_runs(api_client, conn, example_data):
    save_as(conn, example_data, "scn-a")
    save_as(conn, example_data, "scn-b", "pending_approval")
    create_run(conn, saved_plan_id(conn, "scn-a"), run_key="run-list-a")

    response = api_client.get("/api/scenarios")

    assert response.status_code == 200
    assert [ScenarioSummary.model_validate(item) for item in response.json()] == [
        summary(example_data, "scn-a", "approved", 1),
        summary(example_data, "scn-b", "pending_approval", 0),
    ]


def test_the_list_is_empty_with_no_saved_scenarios(api_client):
    response = api_client.get("/api/scenarios")

    assert response.status_code == 200
    assert response.json() == []


def test_the_list_is_oldest_first(api_client, conn, example_data):
    # Everything a test saves shares one created_at (it's one transaction), so set it by hand.
    for scenario_id, saved_at in (("scn-a", "2026-11-03"), ("scn-b", "2026-11-01"), ("scn-c", "2026-11-02")):
        save_as(conn, example_data, scenario_id)
        conn.execute("UPDATE ocmer.test_plans SET created_at = %s WHERE scenario_key = %s", (saved_at, scenario_id))

    assert [item["scenario_id"] for item in api_client.get("/api/scenarios").json()] == ["scn-b", "scn-c", "scn-a"]


@pytest.mark.parametrize(
    ("approval_status", "expected"),
    [("approved", ["scn-a"]), ("pending_approval", ["scn-b"]), ("rejected", ["scn-c"])],
)
def test_the_list_can_be_filtered_by_approval_status(api_client, conn, example_data, approval_status, expected):
    save_as(conn, example_data, "scn-a")
    save_as(conn, example_data, "scn-b", "pending_approval")
    save_as(conn, example_data, "scn-c", "pending_approval")
    reject(api_client, "scn-c")

    response = api_client.get("/api/scenarios", params={"approval_status": approval_status})

    assert response.status_code == 200
    assert [item["scenario_id"] for item in response.json()] == expected


def test_an_unknown_approval_status_is_a_422_and_not_logged_as_a_rejected_scenario(api_client, caplog):
    with caplog.at_level(logging.INFO, logger="uvicorn.error"):
        response = api_client.get("/api/scenarios", params={"approval_status": "maybe"})

    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["query", "approval_status"]
    assert "Scenario rejection" not in caplog.text


def test_reading_a_scenario_returns_its_settings_test_cases_and_decision(api_client, conn, example_data):
    save_scenario(conn, Scenario.model_validate(example_data))

    response = api_client.get(f"/api/scenarios/{SCENARIO_ID}")

    assert response.status_code == 200
    detail = SavedScenarioDetail.model_validate(response.json())
    assert detail.scenario == Scenario.model_validate(example_data)
    # A scenario a person saved is approved without a review, so nobody decided it.
    assert detail.approval == PlanDecision(
        scenario_id=SCENARIO_ID, approval_status="approved", decided_by=None, decided_at=None, reason=None
    )


def test_reading_a_rejected_draft_returns_who_rejected_it_when_and_why(api_client, draft):
    rejection = reject(api_client, draft, decided_by="reviewer").json()

    approval = api_client.get(f"/api/scenarios/{draft}").json()["approval"]

    assert approval == rejection
    assert (approval["approval_status"], approval["decided_by"], approval["reason"]) == (
        "rejected",
        "reviewer",
        "Out of scope",
    )


def test_reading_an_unknown_scenario_is_a_404(api_client):
    response = api_client.get("/api/scenarios/scn-unknown")

    assert response.status_code == 404
    assert response.json() == {"detail": "Scenario scn-unknown not found"}


def test_a_scenario_name_is_not_taken_as_its_id(api_client, conn, example_data):
    # load_scenario also finds a scenario by its name, but these endpoints only take an ID.
    save_scenario(conn, Scenario.model_validate({**example_data, "scenario_name": "scn-by-name"}))

    assert api_client.get("/api/scenarios/scn-by-name").status_code == 404
    assert api_client.delete("/api/scenarios/scn-by-name").status_code == 404
    assert saved_plan_id(conn) is not None


def row_counts(conn):
    tables = ("test_plans", "test_plan_cases", "test_cases", "environment_configurations")
    return {table: conn.execute(f"SELECT count(*) FROM ocmer.{table}").fetchone()[0] for table in tables}


def test_a_scenario_with_no_runs_is_deleted_with_its_test_cases_and_configuration(api_client, conn, example_data):
    before = row_counts(conn)
    save_scenario(conn, Scenario.model_validate(example_data))

    response = api_client.delete(f"/api/scenarios/{SCENARIO_ID}")

    assert response.status_code == 204
    assert response.content == b""
    assert row_counts(conn) == before
    assert api_client.get(f"/api/scenarios/{SCENARIO_ID}").status_code == 404


def test_a_rejected_drafts_id_can_be_saved_again_once_it_is_deleted(api_client, example_data, draft):
    reject(api_client, draft)
    assert api_client.post("/api/scenarios", json=example_data).status_code == 409

    assert api_client.delete(f"/api/scenarios/{draft}").status_code == 204

    response = api_client.post("/api/scenarios", json=example_data)
    assert response.status_code == 201
    assert response.json()["approval_status"] == "approved"


def test_a_scenario_with_runs_is_not_deleted_and_keeps_its_runs(api_client, conn, example_data):
    save_scenario(conn, Scenario.model_validate(example_data))
    plan_id = saved_plan_id(conn)
    create_run(conn, plan_id, run_key="run-keep-01")
    create_run(conn, plan_id, run_key="run-keep-02")
    before = row_counts(conn)

    response = api_client.delete(f"/api/scenarios/{SCENARIO_ID}")

    assert response.status_code == 409
    assert response.json() == {"detail": f"Scenario {SCENARIO_ID} has 2 runs, so it can't be deleted"}
    assert row_counts(conn) == before
    assert saved_plan_id(conn) == plan_id
    assert api_client.get("/api/runs/run-keep-01").status_code == 200
    assert api_client.get("/api/scenarios").json()[0]["run_count"] == 2


def test_deleting_keeps_a_configuration_another_scenario_uses(api_client, conn, example_data):
    save_as(conn, example_data, "scn-a")
    save_as(conn, example_data, "scn-b")
    # save_scenario gives every scenario its own configuration, so share one by hand.
    conn.execute(
        """
        UPDATE ocmer.test_plans
        SET config_id = (SELECT config_id FROM ocmer.test_plans WHERE scenario_key = 'scn-a')
        WHERE scenario_key = 'scn-b'
        """
    )

    assert api_client.delete("/api/scenarios/scn-a").status_code == 204

    assert api_client.get("/api/scenarios/scn-b").status_code == 200


def test_deleting_an_unknown_scenario_is_a_404(api_client):
    response = api_client.delete("/api/scenarios/scn-unknown")

    assert response.status_code == 404
    assert response.json() == {"detail": "Scenario scn-unknown not found"}


@pytest.mark.parametrize(
    ("method", "path"),
    [("get", "/api/scenarios"), ("get", f"/api/scenarios/{SCENARIO_ID}"), ("delete", f"/api/scenarios/{SCENARIO_ID}")],
)
def test_listing_reading_and_deleting_answer_503_when_the_database_is_unreachable(api_client, method, path):
    def unreachable():
        raise psycopg.OperationalError("connection failed")

    app.dependency_overrides[get_conn] = unreachable  # the api_client fixture removes it afterwards

    response = getattr(api_client, method)(path)

    assert response.status_code == 503
    assert response.json() == {"detail": "The database is not reachable."}

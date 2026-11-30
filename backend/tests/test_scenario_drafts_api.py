"""POST /api/scenarios/drafts: draft a scenario with the AI planner and save it waiting for approval (5.5.2).

Most tests replace the AI planner's route function (generate_scenario, Epic 3) with a fake, so they
need no Ollama. The last one runs the real planner with Ollama's answer faked. Needs a running
PostgreSQL (see README), except the tests marked as not needing it. Skipped if it can't connect.
"""

import json
from copy import deepcopy

import httpx
import psycopg
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from ocmer.api.app import app
from ocmer.api.deps import get_conn, get_start_pipeline
from ocmer.api.routes import ollama
from ocmer.api.routes import scenarios as scenario_routes
from ocmer.api.schemas.ai_scenarios import ScenarioGenerateResponse
from ocmer.api.schemas.scenarios import Scenario
from ocmer.services.scenario_generation import load_template_catalog
from ocmer.services.scenario_validation import load_scenario_schema

CATALOG = load_template_catalog()
OS_CHECK = next(template for template in CATALOG["templates"] if template["template_id"] == "linux-basic-os-check")
GOAL = "Verify that the target runs Ubuntu 24.04"  # one of OS_CHECK's supported goals
SAVED_NAME = OS_CHECK["scenario"]["scenario_name"]  # "Linux target operating system check"


def answer(**changes):
    """The AI planner's answer: OS_CHECK's scenario, with any fields the AI changed."""
    return ScenarioGenerateResponse(
        model="test-model",
        template_id=OS_CHECK["template_id"],
        candidate={**deepcopy(OS_CHECK["scenario"]), **changes},
    )


class FakePlanner:
    """Stands in for the AI planner: gives each answer in turn (the last one again after that), and
    records each goal it was asked. An answer that's an HTTPException is raised, as the planner does."""

    def __init__(self):
        self.answers = [answer()]
        self.goals = []

    async def __call__(self, request):
        self.goals.append(request.goal)
        reply = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(reply, Exception):
            raise reply
        return reply


@pytest.fixture
def planner(monkeypatch):
    fake = FakePlanner()
    monkeypatch.setattr(scenario_routes, "generate_scenario", fake)
    return fake


@pytest.fixture
def started():
    """Stands in for the run pipeline, so starting a run never touches Docker."""
    plans = []
    app.dependency_overrides[get_start_pipeline] = lambda: plans.append
    yield plans
    app.dependency_overrides.pop(get_start_pipeline, None)


def draft(client, goal=GOAL):
    return client.post("/api/scenarios/drafts", json={"goal": goal})


def plan_count(conn):
    return conn.execute("SELECT count(*) FROM ocmer.test_plans").fetchone()[0]


def waiting(client):
    return [
        (summary["scenario_id"], summary["scenario_name"])
        for summary in client.get("/api/scenarios", params={"approval_status": "pending_approval"}).json()
    ]


def test_a_draft_is_saved_waiting_for_approval_under_the_ais_id_and_name(api_client, conn, planner):
    planner.answers = [answer(scenario_id="scn-ubuntu-version-draft", scenario_name="Ubuntu version draft")]

    response = draft(api_client)

    assert response.status_code == 201
    assert response.json() == {
        "scenario_id": "scn-ubuntu-version-draft",
        "scenario_name": "Ubuntu version draft",
        "approval_status": "pending_approval",
        "template_id": "linux-basic-os-check",
        "model": "test-model",
    }
    assert planner.goals == [GOAL]
    detail = api_client.get("/api/scenarios/scn-ubuntu-version-draft").json()
    assert detail["approval"]["approval_status"] == "pending_approval"
    assert detail["approval"]["decided_by"] is None
    assert Scenario.model_validate(detail["scenario"]) == Scenario.model_validate(
        {**OS_CHECK["scenario"], "scenario_id": "scn-ubuntu-version-draft", "scenario_name": "Ubuntu version draft"}
    )
    assert ("scn-ubuntu-version-draft", "Ubuntu version draft") in waiting(api_client)


def test_a_draft_cant_be_run_until_a_person_approves_it(api_client, conn, planner, started):
    scenario_id = draft(api_client).json()["scenario_id"]

    response = api_client.post(f"/api/scenarios/{scenario_id}/runs")

    assert response.status_code == 409
    assert response.json() == {
        "detail": f"Scenario {scenario_id} is waiting for approval; only approved scenarios can be run"
    }
    assert started == []


def test_a_draft_that_keeps_a_saved_scenarios_id_and_name_gets_its_own_and_leaves_that_one_alone(
    api_client, conn, planner
):
    # The template saved from the examples, approved: the AI often keeps its ID and name.
    assert api_client.post("/api/scenarios", json=OS_CHECK["scenario"]).status_code == 201
    saved = api_client.get("/api/scenarios/scn-linux-basic-os-check").json()

    response = draft(api_client)

    assert response.status_code == 201
    assert (response.json()["scenario_id"], response.json()["scenario_name"]) == (
        "scn-linux-basic-os-check-2",
        f"{SAVED_NAME} (2)",
    )
    assert api_client.get("/api/scenarios/scn-linux-basic-os-check").json() == saved


def test_each_draft_from_the_same_answer_gets_the_next_free_id_and_name(api_client, conn, planner):
    drafted = [(body["scenario_id"], body["scenario_name"]) for body in (draft(api_client).json() for _ in range(3))]

    assert drafted == [
        ("scn-linux-basic-os-check", SAVED_NAME),
        ("scn-linux-basic-os-check-2", f"{SAVED_NAME} (2)"),
        ("scn-linux-basic-os-check-3", f"{SAVED_NAME} (3)"),
    ]
    assert set(drafted) <= set(waiting(api_client))


def test_a_draft_whose_name_alone_is_taken_keeps_its_id(api_client, conn, planner):
    assert api_client.post("/api/scenarios", json={**OS_CHECK["scenario"], "scenario_id": "scn-other"}).status_code == 201

    body = draft(api_client).json()

    assert (body["scenario_id"], body["scenario_name"]) == ("scn-linux-basic-os-check", f"{SAVED_NAME} (2)")


@pytest.mark.parametrize("page", ["new", "Examples"])
def test_a_draft_whose_id_names_a_page_gets_a_free_one(api_client, conn, planner, page):
    planner.answers = [answer(scenario_id=page)]

    body = draft(api_client).json()

    assert body["scenario_id"] == f"{page}-2"


def test_an_id_or_name_at_full_length_is_shortened_so_its_ending_fits():
    """No database needed."""
    taken = {"a" * 93, "b" * 150}.__contains__

    assert scenario_routes._first_free("a" * 93, taken, lambda n: f"-{n}", 93) == "a" * 91 + "-2"
    assert scenario_routes._first_free("b" * 150, taken, lambda n: f" ({n})", 150) == "b" * 146 + " (2)"
    assert scenario_routes._first_free("free", taken, lambda n: f"-{n}", 93) == "free"


def test_the_lengths_a_draft_is_fitted_to_are_the_formats():
    """No database needed."""
    properties = load_scenario_schema()["properties"]

    assert scenario_routes.SCENARIO_ID_MAX_LENGTH == properties["scenario_id"]["maxLength"]
    assert scenario_routes.SCENARIO_NAME_MAX_LENGTH == properties["scenario_name"]["maxLength"]


@pytest.mark.parametrize(
    "code, detail",
    [
        (422, "The goal is not supported by the available scenario templates."),
        (502, "Ollama returned an invalid scenario response structure."),
        (503, "Could not reach Ollama. Start the Ollama service and check OCMER_OLLAMA_BASE_URL."),
        (504, "Ollama took too long to generate a response."),
    ],
)
def test_the_ai_planners_errors_are_answered_as_they_are_and_nothing_is_saved(api_client, conn, planner, code, detail):
    before = plan_count(conn)
    planner.answers = [HTTPException(code, detail=detail)]

    response = draft(api_client)

    assert (response.status_code, response.json()) == (code, {"detail": detail})
    assert plan_count(conn) == before


def test_a_draft_that_fails_the_scenario_check_is_a_502_logged_as_a_rejection_and_not_saved(
    api_client, conn, planner, caplog
):
    before = plan_count(conn)
    planner.answers = [answer(test_cases=[])]

    response = draft(api_client)

    assert response.status_code == 502
    assert response.json()["detail"].startswith("The AI's draft isn't a valid scenario, so nothing was saved.")
    assert plan_count(conn) == before
    assert "scenario_rejected" in caplog.text
    assert "POST /api/scenarios/drafts" in caplog.text


@pytest.fixture
def no_database():
    """The goal is checked before the database is used: no connection is opened."""
    app.dependency_overrides[get_conn] = lambda: None
    yield
    app.dependency_overrides.pop(get_conn, None)


@pytest.mark.parametrize(
    "body",
    [{}, {"goal": ""}, {"goal": "   "}, {"goal": "x" * 1001}, {"goal": GOAL, "model": "another-model"}],
)
def test_a_missing_blank_or_too_long_goal_is_a_422_and_the_ai_isnt_asked(no_database, planner, body):
    """No database needed."""
    response = TestClient(app).post("/api/scenarios/drafts", json=body)

    assert response.status_code == 422
    assert planner.goals == []


def test_when_the_database_cant_be_reached_its_a_503_and_the_ai_isnt_asked(planner):
    """No database needed."""

    def unreachable():
        raise psycopg.OperationalError("connection refused")

    app.dependency_overrides[get_conn] = unreachable
    try:
        response = draft(TestClient(app))
    finally:
        app.dependency_overrides.pop(get_conn, None)

    assert (response.status_code, response.json()) == (503, {"detail": "The database is not reachable."})
    assert planner.goals == []


def test_the_real_ai_planner_drafts_with_ollama_faked_and_the_draft_is_saved(api_client, conn, monkeypatch):
    monkeypatch.setattr(ollama.settings, "ollama_base_url", "http://ollama.test:11434")
    monkeypatch.setattr(ollama.settings, "ollama_model", "test-model")
    candidate = {**deepcopy(OS_CHECK["scenario"]), "scenario_id": "scn-ubuntu-24-check", "scenario_name": "Ubuntu 24.04 check"}
    prompts = []

    def ollama_answers(request):
        prompts.append(json.loads(request.content)["prompt"])
        output = {"supported": True, "template_id": OS_CHECK["template_id"], "candidate": candidate}
        return httpx.Response(200, json={"model": "test-model", "response": json.dumps(output), "done": True})

    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        ollama.httpx,
        "AsyncClient",
        lambda **kwargs: real_client(transport=httpx.MockTransport(ollama_answers), **kwargs),
    )

    response = draft(api_client)

    assert response.status_code == 201, response.text
    assert response.json() == {
        "scenario_id": "scn-ubuntu-24-check",
        "scenario_name": "Ubuntu 24.04 check",
        "approval_status": "pending_approval",
        "template_id": "linux-basic-os-check",
        "model": "test-model",
    }
    assert len(prompts) == 1 and json.dumps(GOAL) in prompts[0]
    assert ("scn-ubuntu-24-check", "Ubuntu 24.04 check") in waiting(api_client)

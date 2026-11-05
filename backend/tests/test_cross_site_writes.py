"""Another website can't change anything through the operator's browser, since the API has no sign-in.

Needs a running PostgreSQL (see README). Skipped if it can't connect.
"""

import pytest

from ocmer.api.schemas.scenarios import Scenario
from ocmer.db.runs import create_run
from ocmer.db.scenarios import save_scenario

SCENARIO_ID = "scn-ssh-password-auth-check"  # the example scenario's ID
REFUSED = {"detail": "Requests from another website can't change anything here."}


@pytest.fixture
def draft(conn, example_data):
    """The example scenario saved as an AI draft waiting for approval."""
    save_scenario(conn, Scenario.model_validate(example_data), approval_status="pending_approval")


def approval_status(conn):
    query = "SELECT approval_status FROM ocmer.test_plans WHERE scenario_key = %s"
    return conn.execute(query, (SCENARIO_ID,)).fetchone()[0]


@pytest.mark.parametrize("site", ["cross-site", "same-site", "a-value-browsers-may-add-later"])
def test_another_site_can_not_approve_a_draft(api_client, conn, draft, site):
    response = api_client.post(f"/api/scenarios/{SCENARIO_ID}/approve", headers={"Sec-Fetch-Site": site})

    assert response.status_code == 403
    assert response.json() == REFUSED
    assert approval_status(conn) == "pending_approval"


@pytest.mark.parametrize("headers", [{"Sec-Fetch-Site": "same-origin"}, {"Sec-Fetch-Site": "none"}, {}])
def test_the_dashboard_the_api_docs_and_scripts_can_approve(api_client, conn, draft, headers):
    response = api_client.post(f"/api/scenarios/{SCENARIO_ID}/approve", headers=headers)

    assert response.status_code == 200
    assert approval_status(conn) == "approved"


def test_another_site_can_not_kill_a_run(api_client, conn, example_data):
    plan_id = save_scenario(conn, Scenario.model_validate(example_data))
    create_run(conn, plan_id, run_key="run-0001")

    response = api_client.post(
        "/api/runs/run-0001/kill", json={"reason": "A reason"}, headers={"Sec-Fetch-Site": "cross-site"}
    )

    assert response.status_code == 403
    run = api_client.get("/api/runs/run-0001").json()
    assert (run["status"], run["killed_at"]) == ("pending", None)


@pytest.mark.parametrize(
    "path",
    [
        "/api/scenarios",
        "/api/scenarios/validate",
        f"/api/scenarios/{SCENARIO_ID}/reject",
        "/api/ollama/generate",
        "/api/ollama/scenario",
    ],
)
def test_every_other_post_is_refused_from_another_site(api_client, path):
    response = api_client.post(path, json={}, headers={"Sec-Fetch-Site": "cross-site"})

    assert response.status_code == 403
    assert response.json() == REFUSED


def test_reading_from_another_site_is_left_to_cors(api_client):
    assert api_client.get("/api/runs", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 200

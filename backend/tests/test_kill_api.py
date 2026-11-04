"""POST /api/runs/{run_id}/kill (5.4.1): stop a pending or running run and record who stopped it and why.

The environment teardown is replaced with a fake, so these tests never touch Docker. Needs a running
PostgreSQL (see README). Skipped if it can't connect.
"""

from datetime import datetime

import psycopg
import pytest

from ocmer.api.app import app
from ocmer.api.deps import get_conn, get_tear_down
from ocmer.api.schemas.runs import KillResponse
from ocmer.api.schemas.scenarios import Scenario
from ocmer.db.runs import (
    STALE_KILL_SECONDS,
    claim_kill,
    create_run,
    finish_run,
    mark_run_started,
    record_test_result,
)
from ocmer.db.scenarios import save_scenario
from ocmer.services.kill_switch import Cleanup, TeardownUnavailable

UNAVAILABLE = (
    "The run's environment couldn't be reached, so the run wasn't stopped. "
    "Check that Docker is running, then try again."
)


class FakeTearDown:
    """Stands in for tear_down_run: records the runs it was asked to stop and answers as set up.

    during, if set, runs once while the environment is being torn down.
    """

    def __init__(self):
        self.result = Cleanup("verified")
        self.calls = []
        self.during = None

    def __call__(self, run_id):
        self.calls.append(run_id)
        if self.during is not None:
            during, self.during = self.during, None
            during()
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


@pytest.fixture
def tear_down(api_client):
    fake = FakeTearDown()
    app.dependency_overrides[get_tear_down] = lambda: fake
    yield fake
    app.dependency_overrides.pop(get_tear_down, None)


@pytest.fixture
def plan_id(conn, example_data):
    return save_scenario(conn, Scenario.model_validate(example_data))


@pytest.fixture
def running(conn, plan_id):
    """A running run whose first test case has passed."""
    create_run(conn, plan_id, run_key="run-0001")
    mark_run_started(conn, "run-0001")
    record_test_result(conn, "run-0001", "tc-01", "pass", actual_outcome="The setting is enabled.")
    return "run-0001"


def kill(api_client, run_id, **body):
    return api_client.post(f"/api/runs/{run_id}/kill", json={"reason": "Target CPU pinned", **body})


def get_run(api_client, run_id):
    return api_client.get(f"/api/runs/{run_id}").json()


def test_killing_a_running_run_tears_it_down_and_records_who_and_why(api_client, tear_down, conn, running):
    conn.execute("SET TIME ZONE 'America/New_York'")  # the API's times are UTC whatever the database's are

    response = kill(api_client, running)

    assert response.status_code == 202
    body = response.json()
    KillResponse.model_validate(body)
    assert body == {
        "run_id": running,
        "status": "killed",
        "killed_by": "operator",
        "killed_at": body["killed_at"],
        "kill_reason": "Target CPU pinned",
    }
    assert body["killed_at"].endswith("Z")
    assert tear_down.calls == [running]

    run = get_run(api_client, running)
    assert run["status"] == "killed"
    assert (run["killed_by"], run["killed_at"], run["kill_reason"]) == (
        "operator", body["killed_at"], "Target CPU pinned"
    )
    assert run["ended_at"] is not None
    assert (run["cleanup_status"], run["cleanup_error"]) == ("verified", None)
    # Results up to the kill are kept, and the test case that hadn't run is marked not_run.
    assert [case["result"] for case in run["test_cases"]] == ["pass", "not_run"]


def test_a_pending_run_can_be_killed(api_client, tear_down, conn, plan_id):
    create_run(conn, plan_id, run_key="run-0002")

    response = kill(api_client, "run-0002", requested_by="  Avery  ")

    assert response.status_code == 202
    assert response.json()["killed_by"] == "Avery"
    run = get_run(api_client, "run-0002")
    assert (run["status"], run["started_at"], run["cleanup_status"]) == ("killed", None, "verified")


def test_what_teardown_left_behind_is_recorded(api_client, tear_down, running):
    tear_down.result = Cleanup("failed", "Still present after teardown: network ocmer-run-0001-network.")

    assert kill(api_client, running).status_code == 202

    run = get_run(api_client, running)
    assert run["status"] == "killed"
    assert (run["cleanup_status"], run["cleanup_error"]) == (
        "failed", "Still present after teardown: network ocmer-run-0001-network."
    )


def test_an_unreachable_environment_leaves_the_run_active(api_client, tear_down, running):
    tear_down.result = TeardownUnavailable("Cannot connect to the Docker daemon")

    response = kill(api_client, running)

    assert response.status_code == 502
    assert response.json() == {"detail": UNAVAILABLE}
    run = get_run(api_client, running)
    assert run["status"] == "running"
    assert [run[field] for field in ("killed_by", "killed_at", "kill_reason", "cleanup_status")] == [None] * 4

    # Once Docker is back, the kill can be tried again.
    tear_down.result = Cleanup("verified")
    assert kill(api_client, running).status_code == 202
    assert tear_down.calls == [running, running]


def test_an_unexpected_teardown_error_also_leaves_the_run_active(api_client, tear_down, running):
    tear_down.result = RuntimeError("something unexpected")

    with pytest.raises(RuntimeError):
        kill(api_client, running)

    run = get_run(api_client, running)
    assert (run["status"], run["killed_at"]) == ("running", None)


def test_a_second_request_while_the_run_is_being_killed_does_not_tear_down_again(
    api_client, tear_down, conn, running
):
    first = claim_kill(conn, running, "operator", "first request")  # a request that's still tearing down

    response = kill(api_client, running, requested_by="someone else")

    assert response.status_code == 202
    body = response.json()
    assert (body["status"], body["killed_by"], body["kill_reason"]) == ("running", "operator", "first request")
    assert datetime.fromisoformat(body["killed_at"]) == first.killed_at
    assert tear_down.calls == []


def test_a_kill_taken_over_during_its_teardown_gets_a_normal_answer(api_client, tear_down, conn, running):
    answers = []

    def taken_over_and_finished_first():
        conn.execute(
            "UPDATE ocmer.scenario_executions SET killed_at = killed_at - make_interval(secs => %s)"
            " WHERE run_key = %s",
            (STALE_KILL_SECONDS + 1, running),
        )
        tear_down.result = Cleanup("failed", "Still present after teardown: network ocmer-run-0001-network.")
        answers.append(kill(api_client, running, requested_by="second"))
        tear_down.result = Cleanup("verified")

    tear_down.during = taken_over_and_finished_first

    answers.append(kill(api_client, running, requested_by="first"))

    assert [answer.status_code for answer in answers] == [202, 202]
    assert answers[0].json() == answers[1].json()
    assert (answers[0].json()["status"], answers[0].json()["killed_by"]) == ("killed", "second")
    run = get_run(api_client, running)
    assert (run["status"], run["killed_by"]) == ("killed", "second")
    # The request that finished last made the more recent check.
    assert (run["cleanup_status"], run["cleanup_error"]) == ("verified", None)


def test_a_run_that_finished_another_way_during_the_kill_is_a_409(api_client, tear_down, conn, running):
    def finished_another_way():
        conn.execute(
            "UPDATE ocmer.scenario_executions SET killed_by = NULL, killed_at = NULL, kill_reason = NULL"
            " WHERE run_key = %s",
            (running,),
        )
        finish_run(conn, running, "passed")

    tear_down.during = finished_another_way

    response = kill(api_client, running)

    assert response.status_code == 409
    assert response.json() == {"detail": "Run run-0001 is passed; only pending or running runs can be killed"}
    run = get_run(api_client, running)
    assert (run["status"], run["cleanup_status"]) == ("passed", "verified")


@pytest.mark.parametrize("status", ["passed", "killed"])
def test_a_finished_run_is_a_409_and_nothing_changes(api_client, tear_down, conn, running, status):
    finish_run(conn, running, status, killed_by="operator", kill_reason="earlier")
    before = get_run(api_client, running)

    response = kill(api_client, running)

    assert response.status_code == 409
    assert response.json() == {"detail": f"Run run-0001 is {status}; only pending or running runs can be killed"}
    assert get_run(api_client, running) == before
    assert tear_down.calls == []


def test_an_unknown_run_is_a_404(api_client, tear_down):
    response = kill(api_client, "run-unknown")

    assert response.status_code == 404
    assert response.json() == {"detail": "Run run-unknown not found"}
    assert tear_down.calls == []


@pytest.mark.parametrize(
    "body",
    [{}, {"reason": ""}, {"reason": "   "}, {"reason": "x" * 501}, {"reason": "ok", "requested_by": "  "}],
    ids=["no reason", "empty reason", "only spaces", "too long", "blank name"],
)
def test_an_invalid_request_is_a_422(api_client, tear_down, running, body):
    response = api_client.post(f"/api/runs/{running}/kill", json=body)

    assert response.status_code == 422
    assert get_run(api_client, running)["status"] == "running"
    assert tear_down.calls == []


def test_an_unreachable_database_is_a_503(api_client, tear_down):
    def unreachable():
        raise psycopg.OperationalError("connection failed")

    app.dependency_overrides[get_conn] = unreachable  # the api_client fixture removes it afterwards

    response = kill(api_client, "run-0001")

    assert response.status_code == 503
    assert tear_down.calls == []

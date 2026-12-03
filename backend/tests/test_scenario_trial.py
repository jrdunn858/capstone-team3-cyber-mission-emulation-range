"""Trying a draft on a temporary range before anyone approves it (3.7).

The trial runs with the real range lifecycle and step runner against the docker fixture's fake Docker,
so no container is started. The lock and the endpoint need a running PostgreSQL (see README), and
are skipped if it can't connect; the endpoint's tests replace the trial itself unless they say not to.
"""

import asyncio
import logging
import time
from copy import deepcopy

import psycopg
import pytest
from fastapi.testclient import TestClient

from ocmer.api import app as app_module
from ocmer.api.app import app
from ocmer.api.deps import get_try_scenario
from ocmer.services import stuck_runs
from ocmer.db.approvals import decide_plan
from ocmer.db.scenarios import save_scenario
from ocmer.services import scenario_trial
from ocmer.services.kill_switch import Cleanup
from ocmer.services.range_lifecycle import _RANGE_ID_PATTERN
from ocmer.services.scenario_trial import (
    NOT_STARTED,
    TRIAL_PREFIX,
    Trial,
    TrialResult,
    release_trial_lock,
    remove_trials_left_behind,
    try_scenario,
    try_trial_lock,
)
from ocmer.services.scenario_validation import validate_scenario
from ocmer.services.step_execution import StepReport, StepRun

DRAFT = {
    "scenario_format_version": "1.0",
    "scenario_id": "scn-lab-hostname-check",
    "scenario_name": "Lab hostname check",
    "target_template": "linux-basic",
    "vulnerability": {"name": "Target configuration audit", "version": "1.0"},
    "environment_config": {"profile": "lab", "replicas": "2", "tool_image": "alpine:3.20"},
    "test_cases": [
        {
            "test_case_id": "tc-hostname",
            "action": "Look for the lab hostname.",
            "expected_outcome": "target.conf names it.",
            "steps": [
                {
                    "action_type": "CLI_COMMAND",
                    "command": "grep -q 'hostname=ocmer-lab-target' /etc/ocmer/config/target.conf",
                    "expected_exit_code": 0,
                }
            ],
        },
        {
            "test_case_id": "tc-no-internet",
            "action": "From the tool container, try to reach the internet.",
            "expected_outcome": "It can't.",
            "steps": [
                {
                    "action_type": "CLI_COMMAND",
                    "command": "! wget -q -T 5 -O /dev/null http://example.com",
                    "expected_exit_code": 0,
                    "run_in": "tool",
                }
            ],
        },
    ],
}
SCENARIO = validate_scenario(DRAFT)
HOSTNAME = DRAFT["test_cases"][0]["steps"][0]["command"]
NO_INTERNET = DRAFT["test_cases"][1]["steps"][0]["command"]


def test_a_trial_runs_each_test_case_on_a_temporary_range_with_the_drafts_settings_and_removes_it(docker, lifecycle):
    trial = try_scenario(SCENARIO, lifecycle, range_id="trial-a")

    assert trial.passed and trial.error is None
    assert [(result.test_case_id, result.result) for result in trial.results] == [
        ("tc-hostname", "pass"),
        ("tc-no-internet", "pass"),
    ]
    assert trial.results[0].actual_outcome.startswith("Step 1 of 1, in target ocmer-trial-a-linux-target-1: ")
    # Each step's result, as a run saves them (2.6.4).
    assert [[(step.number, step.run_in, step.result) for step in result.steps] for result in trial.results] == [
        [(1, "target", "pass")],
        [(1, "tool", "pass")],
    ]
    # Where each step ran: the target, then the tool container.
    assert docker.steps_run == [
        ("ocmer-trial-a-linux-target-1", HOSTNAME),
        ("ocmer-trial-a-tool-1", NO_INTERNET),
    ]
    up, env = next((command, env) for command, env in docker.commands if "up" in command and "compose" in command)
    assert "linux-target=2" in up
    assert (env["TARGET_PROFILE"], env["TOOL_IMAGE"]) == ("lab", "alpine:3.20")
    # Nothing is left of the range.
    assert trial.cleanup == Cleanup("verified")
    assert docker.containers == {} and docker.networks == set()


def test_a_trial_range_has_its_own_kind_of_id_which_the_lifecycle_takes():
    range_id = scenario_trial.new_trial_id()

    assert range_id.startswith(TRIAL_PREFIX) and not range_id.startswith("run-")
    assert _RANGE_ID_PATTERN.fullmatch(range_id)


def test_a_failing_step_fails_its_test_case_and_the_next_one_still_runs(docker, lifecycle):
    docker.steps[HOSTNAME] = StepRun(exit_code=1, seconds=0.1)

    trial = try_scenario(SCENARIO, lifecycle, range_id="trial-b")

    assert not trial.passed
    assert [result.result for result in trial.results] == ["fail", "pass"]
    assert "Failed: ended with exit code 1, expected 0" in trial.results[0].actual_outcome


def test_when_the_range_cant_be_started_every_test_case_is_not_run_and_nothing_is_left(docker, lifecycle):
    docker.fail.add("compose up")

    trial = try_scenario(SCENARIO, lifecycle, range_id="trial-c")

    assert not trial.passed
    assert trial.error.startswith("The temporary range couldn't be started")
    assert [(result.result, result.actual_outcome) for result in trial.results] == [("not_run", NOT_STARTED)] * 2
    assert [result.steps for result in trial.results] == [None, None]
    assert docker.steps_run == []
    assert trial.cleanup.status == "verified"


def test_a_trial_builds_the_drafts_own_target_template(docker, lifecycle):
    ssh_draft = validate_scenario({**DRAFT, "target_template": "linux-ssh"})

    trial = try_scenario(ssh_draft, lifecycle, range_id="trial-ssh")

    env = next(env for command, env in docker.commands if "up" in command and "compose" in command)
    assert (env["TARGET_TYPE"], env["TARGET_IMAGE"]) == ("linux-ssh", "ocmer-linux-ssh-target:latest")
    assert trial.passed and trial.cleanup == Cleanup("verified")


def test_test_cases_still_to_start_when_the_trials_time_runs_out_arent_run(docker, lifecycle, monkeypatch):
    monkeypatch.setattr(scenario_trial, "TRIAL_TIME_LIMIT_SECONDS", 0.05)

    def slow(container, step):
        time.sleep(0.2)
        return StepRun(exit_code=0, seconds=0.2)

    docker.steps[HOSTNAME] = slow

    trial = try_scenario(SCENARIO, lifecycle, range_id="trial-d")

    assert [result.result for result in trial.results] == ["pass", "not_run"]
    assert trial.results[1].actual_outcome == "Not run: the trial's 0.05 seconds ran out before it."
    assert not trial.passed


def test_an_unexpected_failure_still_removes_the_range(docker, lifecycle):
    def breaks(container, step):
        raise RuntimeError("something unexpected")

    docker.steps[HOSTNAME] = breaks

    with pytest.raises(RuntimeError):
        try_scenario(SCENARIO, lifecycle, range_id="trial-e")

    assert docker.containers == {}


# ---- One at a time, and ranges left behind (need PostgreSQL) ------------------------------------------


@pytest.fixture
def other_session(database_url):
    """A second database session, as another request or backend would have."""
    with psycopg.connect(database_url, autocommit=True) as connection:
        yield connection
        release_trial_lock(connection)


def test_one_trial_at_a_time_across_sessions(conn, other_session):
    assert try_trial_lock(other_session)

    assert not try_trial_lock(conn)
    release_trial_lock(other_session)
    assert try_trial_lock(conn)
    release_trial_lock(conn)


@pytest.mark.parametrize(
    "range_id, removed",
    [("trial-left", ["trial-left"]), ("run-20261201-000000-000001", []), ("manual", [])],
)
def test_only_trial_ranges_left_behind_are_removed(conn, docker, lifecycle, range_id, removed):
    """One range at a time: the docker fixture's Docker doesn't tell ranges' containers apart."""
    lifecycle.create(range_id)
    lifecycle.start(range_id)

    assert remove_trials_left_behind(conn, lifecycle) == removed

    assert {entry["range_id"] for entry in lifecycle.list()["ranges"]} == {range_id} - set(removed)
    assert try_trial_lock(conn)  # the lock was let go
    release_trial_lock(conn)


def test_nothing_is_removed_while_a_trial_is_running(conn, other_session, docker, lifecycle):
    lifecycle.create("trial-running")
    try_trial_lock(other_session)

    assert remove_trials_left_behind(conn, lifecycle) == []
    assert [entry["range_id"] for entry in lifecycle.list()["ranges"]] == ["trial-running"]


def test_when_the_api_starts_it_starts_removing_trial_ranges_left_behind(monkeypatch):
    """No database needed: the startup steps are faked."""
    started = []
    monkeypatch.setattr(app_module.settings, "migrate_on_startup", True)
    monkeypatch.setattr(app_module, "prepare_database", lambda url: (False, []))
    monkeypatch.setattr(stuck_runs, "on_own_connection", lambda check: [])
    monkeypatch.setattr(stuck_runs, "watch_for_stuck_runs", lambda: asyncio.sleep(3600))
    monkeypatch.setattr(app_module, "_start_removing_trials_left_behind", lambda: started.append(True))

    with TestClient(app_module.app) as client:
        assert client.get("/openapi.json").status_code == 200

    assert started == [True]


def test_trial_ranges_left_behind_are_removed_on_a_connection_of_their_own(monkeypatch, caplog):
    """No database needed."""
    checks = []
    monkeypatch.setattr(stuck_runs, "on_own_connection", lambda check: checks.append(check) or ["trial-left"])

    with caplog.at_level(logging.INFO):
        app_module._remove_trials_left_behind()

    assert checks == [scenario_trial.remove_trials_left_behind]
    assert "Removed trial ranges left behind: trial-left" in caplog.text


def test_a_failure_to_remove_trial_ranges_never_stops_the_api(monkeypatch, caplog):
    """No database needed."""

    def database_gone(check):
        raise psycopg.OperationalError("the database went away")

    monkeypatch.setattr(stuck_runs, "on_own_connection", database_gone)

    app_module._remove_trials_left_behind()

    assert "Couldn't remove the trial ranges left behind" in caplog.text


# ---- POST /api/scenarios/{scenario_id}/trial (needs PostgreSQL) ---------------------------------------


class FakeTrial:
    """Stands in for try_scenario: records each scenario it's given and answers with a trial that passed."""

    def __init__(self):
        self.tried = []
        self.raises = None

    def __call__(self, scenario):
        self.tried.append(scenario.scenario_id)
        if self.raises:
            raise self.raises
        results = [
            TrialResult(
                case.test_case_id,
                case.action,
                case.expected_outcome,
                "pass",
                "Passed: ended with exit code 0, as expected (0.2 s).",
                0.2,
                steps=tuple(
                    StepReport(number, step.command, step.run_in or "target", "pass", exit_code=0, duration_seconds=0.2)
                    for number, step in enumerate(case.steps or [], start=1)
                ),
            )
            for case in scenario.test_cases
        ]
        return Trial("trial-20261201-194512-123456", results, None, Cleanup("verified"))


@pytest.fixture
def trials():
    fake = FakeTrial()
    app.dependency_overrides[get_try_scenario] = lambda: fake
    yield fake
    app.dependency_overrides.pop(get_try_scenario, None)


@pytest.fixture
def draft(conn):
    """The draft, saved waiting for approval."""
    save_scenario(conn, deepcopy(DRAFT), approval_status="pending_approval")
    return DRAFT["scenario_id"]


def counts(conn):
    return conn.execute(
        "SELECT (SELECT count(*) FROM ocmer.scenario_executions),"
        " (SELECT approval_status FROM ocmer.test_plans WHERE scenario_key = %s)",
        (DRAFT["scenario_id"],),
    ).fetchone()


def test_trying_a_draft_answers_how_each_test_case_turned_out_and_saves_nothing(api_client, conn, trials, draft):
    before = counts(conn)

    response = api_client.post(f"/api/scenarios/{draft}/trial")

    assert response.status_code == 200, response.text
    assert response.json() == {
        "scenario_id": draft,
        "range_id": "trial-20261201-194512-123456",
        "passed": True,
        "test_cases": [
            {
                "test_case_id": case["test_case_id"],
                "action": case["action"],
                "expected_outcome": case["expected_outcome"],
                "actual_outcome": "Passed: ended with exit code 0, as expected (0.2 s).",
                "result": "pass",
                "duration_seconds": 0.2,
                # Each step's result, as a run's page shows them (2.6.4).
                "steps": [
                    {
                        "number": number,
                        "command": step["command"],
                        "run_in": step.get("run_in", "target"),
                        "result": "pass",
                        "container": None,
                        "exit_code": 0,
                        "duration_seconds": 0.2,
                        "summary": None,
                        "output": None,
                        "errors": None,
                    }
                    for number, step in enumerate(case["steps"], start=1)
                ],
            }
            for case in DRAFT["test_cases"]
        ],
        "error": None,
        "cleanup_status": "verified",
        "cleanup_error": None,
    }
    assert trials.tried == [draft]
    assert counts(conn) == before == (before[0], "pending_approval")  # no run, and still waiting


@pytest.mark.parametrize("decision", ["approved", "rejected"])
def test_only_a_draft_waiting_for_approval_can_be_tried(api_client, conn, trials, draft, decision):
    decide_plan(conn, draft, decision, "operator", "Checked" if decision == "rejected" else None)

    response = api_client.post(f"/api/scenarios/{draft}/trial")

    assert response.status_code == 409
    assert response.json() == {
        "detail": f"Scenario {draft} is {decision}; only a draft waiting for approval can be tried"
    }
    assert trials.tried == []


def test_an_unknown_scenario_is_a_404(api_client, conn, trials):
    response = api_client.post("/api/scenarios/scn-unknown/trial")

    assert (response.status_code, response.json()) == (404, {"detail": "Scenario scn-unknown not found"})


def test_while_another_draft_is_being_tried_its_a_409(api_client, conn, trials, draft, other_session):
    try_trial_lock(other_session)

    response = api_client.post(f"/api/scenarios/{draft}/trial")

    assert (response.status_code, response.json()) == (
        409,
        {"detail": "Another draft is being tried. Try again when it's finished."},
    )
    assert trials.tried == []


def test_the_lock_is_let_go_even_when_the_trial_fails(api_client, conn, trials, draft, other_session):
    trials.raises = RuntimeError("something unexpected")

    with pytest.raises(RuntimeError):
        api_client.post(f"/api/scenarios/{draft}/trial")

    assert try_trial_lock(other_session)


def test_the_real_trial_runs_with_docker_faked(api_client, conn, draft, docker, lifecycle):
    app.dependency_overrides[get_try_scenario] = lambda: lambda scenario: try_scenario(scenario, lifecycle)
    try:
        response = api_client.post(f"/api/scenarios/{draft}/trial")
    finally:
        app.dependency_overrides.pop(get_try_scenario, None)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["passed"] and body["range_id"].startswith(TRIAL_PREFIX)
    assert [case["result"] for case in body["test_cases"]] == ["pass", "pass"]
    assert body["cleanup_status"] == "verified"
    assert docker.containers == {}

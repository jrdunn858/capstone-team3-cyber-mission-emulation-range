"""POST /api/scenarios/{scenario_id}/runs (5.5.4): start a run of an approved scenario.

The background step that carries the run out (start_pipeline, 5.14.1) is replaced with a fake, so
these tests never touch Docker or start a thread. The last two use the real one, on a database of
their own and a fake Docker. Needs a running PostgreSQL (see README). Skipped if it can't connect.
"""

import dataclasses
import json
import logging
import re

import psycopg
import pytest
from fastapi.testclient import TestClient

from ocmer.api.app import app
from ocmer.api.deps import get_conn, get_start_pipeline, get_start_pipelines_in_turn
from ocmer.api.routes import scenarios as scenario_routes
from ocmer.api.schemas.runs import RunsToCompare, RunSummary
from ocmer.api.schemas.scenarios import Scenario
from ocmer.config import settings
from ocmer.db import runs as runs_module
from ocmer.db.approvals import PlanNotFound, decide_plan
from ocmer.db.run_queries import get_run_detail
from ocmer.db.runs import finish_run
from ocmer.db.scenarios import save_scenario
from ocmer.db.setup import prepare_database
from ocmer.services import target_types
from ocmer.services.run_pipeline import start_pipeline, start_pipelines_in_turn
from ocmer.services.scenario_validation import ScenarioValidationError

SCENARIO_ID = "scn-ssh-password-auth-check"  # the example scenario's ID
# How long a test waits for the background pipeline before failing, in seconds.
WAIT = 20


@pytest.fixture
def started(api_client):
    """Stands in for start_pipeline: the test plans the endpoint asked to have carried out."""
    plans = []
    app.dependency_overrides[get_start_pipeline] = lambda: plans.append
    yield plans
    app.dependency_overrides.pop(get_start_pipeline, None)


def save(conn, example_data, approval_status="approved", **changes):
    save_scenario(conn, Scenario.model_validate({**example_data, **changes}), approval_status=approval_status)


def run(api_client, scenario_id=SCENARIO_ID):
    return api_client.post(f"/api/scenarios/{scenario_id}/runs")


def run_count(conn):
    return conn.execute("SELECT count(*) FROM ocmer.scenario_executions").fetchone()[0]


def test_running_an_approved_scenario_creates_a_pending_run_and_starts_the_pipeline(
    api_client, conn, started, example_data
):
    save(conn, example_data)

    response = run(api_client)

    assert response.status_code == 201
    new_run = response.json()
    RunSummary.model_validate(new_run)
    assert re.fullmatch(r"run-\d{8}-\d{6}-\d{6}", new_run["run_id"])
    assert new_run == {
        "run_id": new_run["run_id"],
        "scenario_id": SCENARIO_ID,
        "scenario_name": example_data["scenario_name"],
        "target_template": example_data["target_template"],
        "status": "pending",
        "started_at": None,
        "ended_at": None,
        "duration_seconds": None,
    }
    # The run is there to open at once, with every test case waiting.
    saved = api_client.get(f"/api/runs/{new_run['run_id']}").json()
    assert saved["status"] == "pending"
    assert [case["result"] for case in saved["test_cases"]] == ["pending", "pending"]
    # The pipeline was handed this run, with the profile and replicas its environment gets.
    assert [(plan.run_key, plan.profile, plan.replicas) for plan in started] == [(new_run["run_id"], "baseline", 1)]
    assert saved["environment_config"]["profile"] == "baseline"


def test_each_request_starts_a_run_of_its_own(api_client, conn, started, example_data):
    save(conn, example_data)

    first, second = run(api_client).json(), run(api_client).json()

    assert first["run_id"] != second["run_id"]
    assert [plan.run_key for plan in started] == [first["run_id"], second["run_id"]]
    assert run_count(conn) == 2


def test_an_unknown_scenario_is_a_404(api_client, conn, started):
    response = run(api_client, "scn-unknown")

    assert response.status_code == 404
    assert response.json() == {"detail": "Scenario scn-unknown not found"}
    assert started == []


def test_a_scenario_name_is_not_taken_as_its_id(api_client, conn, started, example_data):
    # build_test_plan also finds a scenario by its name, but the API only takes an ID.
    save(conn, example_data, scenario_name="scn-by-name")

    assert run(api_client, "scn-by-name").status_code == 404
    assert run_count(conn) == 0
    assert started == []


def test_a_scenario_deleted_while_its_run_is_created_is_a_404(api_client, conn, started, example_data, monkeypatch):
    save(conn, example_data)

    def deleted_meanwhile(conn, scenario_key, **settings):
        raise PlanNotFound(f"Scenario {scenario_key} not found")

    # The scenario is there when its ID is checked, and gone when the run is created.
    monkeypatch.setattr(scenario_routes, "build_test_plan", deleted_meanwhile)

    response = run(api_client)

    assert response.status_code == 404
    assert response.json() == {"detail": f"Scenario {SCENARIO_ID} not found"}
    assert started == []


@pytest.mark.parametrize(("decision", "wording"), [(None, "waiting for approval"), ("rejected", "rejected")])
def test_a_scenario_that_isnt_approved_is_a_409_and_nothing_is_created(
    api_client, conn, started, example_data, decision, wording
):
    save(conn, example_data, approval_status="pending_approval")
    if decision is not None:
        decide_plan(conn, SCENARIO_ID, decision, "reviewer", "Out of scope")

    response = run(api_client)

    assert response.status_code == 409
    assert response.json() == {"detail": f"Scenario {SCENARIO_ID} is {wording}; only approved scenarios can be run"}
    assert run_count(conn) == 0
    assert started == []


@pytest.mark.parametrize("settings_saved", [{"replicas": "two"}, {"replicas": "0"}, {"profile": "no-such-profile"}])
def test_settings_saved_before_they_were_checked_are_a_500_and_nothing_is_created(
    api_client, conn, started, example_data, settings_saved
):
    """Since 2.6.1 saving refuses these settings. One saved before then no longer passes the check."""
    save(conn, example_data)
    conn.execute(
        "UPDATE ocmer.environment_configurations SET settings = settings || %s::jsonb WHERE config_name = %s",
        (json.dumps(settings_saved), f"{SCENARIO_ID} config"),
    )

    response = run(api_client)

    assert response.status_code == 500
    assert response.json() == {"detail": f"Saved scenario {SCENARIO_ID} no longer passes the scenario check"}
    assert run_count(conn) == 0
    assert started == []


def test_settings_the_run_cant_use_are_a_409_and_nothing_is_created(
    api_client, conn, started, example_data, monkeypatch
):
    """Should a scenario's settings get past the format and still not suit a run, it's a 409."""
    save(conn, example_data)
    unchecked = Scenario.model_construct(
        **{**Scenario.model_validate(example_data).__dict__, "environment_config": {"replicas": "two"}}
    )
    monkeypatch.setattr(runs_module, "load_scenario", lambda conn, scenario_key: unchecked)

    response = run(api_client)

    assert response.status_code == 409
    assert response.json()["detail"].startswith(f"Scenario {SCENARIO_ID} can't be run with its settings: ")
    assert run_count(conn) == 0
    assert started == []


def test_a_saved_scenario_that_no_longer_passes_the_check_is_a_500_and_not_a_rejected_submission(
    api_client, conn, started, example_data, monkeypatch, caplog
):
    save(conn, example_data)

    def no_longer_valid(conn, scenario_key):
        raise ScenarioValidationError("Scenario validation failed (1 error(s)): test_cases: is too short")

    monkeypatch.setattr(runs_module, "load_scenario", no_longer_valid)

    with caplog.at_level(logging.INFO, logger="uvicorn.error"):
        response = run(api_client)

    assert response.status_code == 500
    assert response.json() == {"detail": f"Saved scenario {SCENARIO_ID} no longer passes the scenario check"}
    assert "Scenario rejection" not in caplog.text
    assert run_count(conn) == 0
    assert started == []


def test_a_run_the_pipeline_cant_take_is_ended_as_error(api_client, conn, example_data):
    save(conn, example_data)

    def cant_start(plan):
        raise RuntimeError("can't start new thread")

    app.dependency_overrides[get_start_pipeline] = lambda: cant_start
    try:
        response = run(api_client)
    finally:
        app.dependency_overrides.pop(get_start_pipeline, None)

    run_id = conn.execute("SELECT run_key FROM ocmer.scenario_executions").fetchone()[0]
    assert response.status_code == 500
    assert response.json() == {"detail": f"Run {run_id} couldn't be started, so it was ended as error"}
    # Nothing carries the run out, so it isn't left pending.
    saved = get_run_detail(conn, run_id)
    assert (saved.status, saved.error_reason) == ("error", "The run couldn't be started: can't start new thread")


def test_an_unreachable_database_is_a_503(api_client, started):
    def unreachable():
        raise psycopg.OperationalError("connection failed")

    app.dependency_overrides[get_conn] = unreachable  # the api_client fixture removes it afterwards

    response = run(api_client)

    assert response.status_code == 503
    assert response.json() == {"detail": "The database is not reachable."}
    assert started == []


def test_the_app_starts_the_real_pipeline():
    # Every test above replaces this step, so nothing else would notice a stand-in left in its place.
    assert get_start_pipeline() is start_pipeline


# ---- Another target template, profile or number of replicas for a run (5.8.3, 1.8.1).


def run_with(api_client, settings, scenario_id=SCENARIO_ID):
    return api_client.post(f"/api/scenarios/{scenario_id}/runs", json=settings)


def known_target_types():
    return ", ".join(sorted(target_types.TARGET_TYPES))


def test_a_run_can_be_given_another_profile_and_number_of_replicas(api_client, conn, started, example_data):
    save(conn, example_data)

    response = run_with(api_client, {"profile": "lab", "replicas": 2})

    assert response.status_code == 201
    run_id = response.json()["run_id"]
    assert [(plan.run_key, plan.profile, plan.replicas) for plan in started] == [(run_id, "lab", 2)]
    # The run shows what it ran with, and keeps the scenario's other settings.
    shown = api_client.get(f"/api/runs/{run_id}").json()["environment_config"]
    assert shown == {**example_data["environment_config"], "profile": "lab", "replicas": "2"}


def test_a_run_can_be_given_another_target_template(api_client, conn, started, example_data):
    save(conn, example_data)  # on linux-basic

    response = run_with(api_client, {"target_template": "linux-ssh", "profile": "lab"})

    assert response.status_code == 201
    run_id = response.json()["run_id"]
    assert response.json()["target_template"] == "linux-ssh"
    # The pipeline is handed the type to build the run's targets as (1.8.1).
    assert [(plan.run_key, plan.target_template, plan.profile, plan.replicas) for plan in started] == [
        (run_id, "linux-ssh", "lab", 1)
    ]
    # The run says what it was built as, and the scenario keeps its own.
    assert api_client.get(f"/api/runs/{run_id}").json()["target_template"] == "linux-ssh"
    assert api_client.get(f"/api/scenarios/{SCENARIO_ID}").json()["scenario"]["target_template"] == "linux-basic"


def test_a_setting_left_out_is_the_scenarios_own(api_client, conn, started, example_data):
    save(conn, example_data, target_template="linux-ssh", environment_config={"profile": "lab", "replicas": "3"})

    for settings in (
        {"replicas": 1},
        {"profile": "baseline", "replicas": None, "target_template": None},
        {"target_template": "linux-basic"},
        {},
    ):
        assert run_with(api_client, settings).status_code == 201

    assert [(plan.target_template, plan.profile, plan.replicas) for plan in started] == [
        ("linux-ssh", "lab", 1),
        ("linux-ssh", "baseline", 3),
        ("linux-basic", "lab", 3),
        ("linux-ssh", "lab", 3),
    ]


@pytest.mark.parametrize(
    "settings",
    [
        {"profile": "staging"},
        {"replicas": 0},
        {"replicas": 6},
        {"replicas": "two"},
        {"target_template": "linux-hardened"},  # not a target type (1.8.1)
        {"target_template": "Linux-SSH"},
        {"target_template": ""},
        {"target_template": 3},
        {"tool_image": "alpine:3.20"},  # the scenario's own tool image is part of what was approved
        ["lab"],
    ],
)
def test_settings_a_run_cant_have_are_a_422_and_nothing_is_created(api_client, conn, started, example_data, settings):
    save(conn, example_data)

    response = run_with(api_client, settings)

    assert response.status_code == 422
    assert run_count(conn) == 0
    assert started == []


def test_a_target_template_that_isnt_a_target_type_is_a_422_naming_the_ones_that_are(
    api_client, conn, started, example_data
):
    save(conn, example_data)

    response = run_with(api_client, {"target_template": "linux-hardened"})

    assert response.status_code == 422
    (problem,) = response.json()["detail"]
    assert problem["loc"] == ["body", "target_template"]
    assert problem["type"] == "unknown_target_template"
    assert problem["msg"] == f"Unknown target template 'linux-hardened'; expected one of: {known_target_types()}"
    assert "linux-basic, linux-ssh" in problem["msg"]


def test_a_target_type_added_to_the_catalog_can_be_given_at_once(
    api_client, conn, started, example_data, target_type_catalog
):
    """The catalog is read when the request comes, as building the run reads it, so the two agree."""
    save(conn, example_data)
    target_type_catalog(dataclasses.replace(target_types.get_target_type("linux-basic"), key="linux-extra"))

    response = run_with(api_client, {"target_template": "linux-extra"})

    assert response.status_code == 201
    assert [plan.target_template for plan in started] == ["linux-extra"]


# ---- One scenario run with each of several settings, to compare the runs (5.8.4).


@pytest.fixture
def started_in_turn(api_client):
    """Stands in for start_pipelines_in_turn: each list of test plans the endpoint asked to have carried out."""
    batches = []
    app.dependency_overrides[get_start_pipelines_in_turn] = lambda: batches.append
    yield batches
    app.dependency_overrides.pop(get_start_pipelines_in_turn, None)


def compare(api_client, *settings, scenario_id=SCENARIO_ID):
    return api_client.post(f"/api/scenarios/{scenario_id}/runs/compare", json={"settings": list(settings)})


def test_each_of_the_settings_gets_a_pending_run_and_they_are_carried_out_in_turn(
    api_client, conn, started_in_turn, example_data
):
    save(conn, example_data)

    response = compare(api_client, {"profile": "baseline"}, {"profile": "lab"}, {"profile": "lab", "replicas": 2})

    assert response.status_code == 201
    RunsToCompare.model_validate(response.json())
    runs = response.json()["runs"]
    assert [entry["status"] for entry in runs] == ["pending"] * 3
    assert len({entry["run_id"] for entry in runs}) == 3
    # One request to carry them all out, in the order of the settings.
    (batch,) = started_in_turn
    assert [(plan.run_key, plan.profile, plan.replicas) for plan in batch] == [
        (runs[0]["run_id"], "baseline", 1),
        (runs[1]["run_id"], "lab", 1),
        (runs[2]["run_id"], "lab", 2),
    ]
    shown = [api_client.get(f"/api/runs/{entry['run_id']}").json()["environment_config"] for entry in runs]
    assert [(settings["profile"], settings["replicas"]) for settings in shown] == [
        ("baseline", "1"), ("lab", "1"), ("lab", "2")
    ]


@pytest.mark.parametrize(
    "settings",
    [
        [{"profile": "baseline"}, {"profile": "default"}],  # one configuration under two names
        [{"profile": "lab"}, {"profile": "lab", "replicas": 1}],  # the scenario's own replicas are 1
        [{}, {"profile": "baseline"}],  # the scenario's own profile is baseline
        [{"target_template": "linux-basic"}, {}],  # the scenario's own target template is linux-basic
        [{"target_template": "linux-ssh", "profile": "default"}, {"target_template": "linux-ssh"}],  # on any type
    ],
)
def test_settings_that_give_the_same_environment_twice_are_a_422_and_nothing_is_created(
    api_client, conn, started_in_turn, example_data, settings
):
    save(conn, example_data)

    response = compare(api_client, *settings)

    assert response.status_code == 422
    assert response.json()["detail"].startswith("Settings 1 and 2 give the same environment (")
    assert run_count(conn) == 0
    assert started_in_turn == []


def test_the_same_environment_twice_is_named_by_its_target_template_profile_and_targets(
    api_client, conn, started_in_turn, example_data
):
    save(conn, example_data)

    response = compare(
        api_client,
        {"target_template": "linux-ssh", "replicas": 2},
        {"profile": "lab", "replicas": 2},
        {"target_template": "linux-ssh", "profile": "default", "replicas": 2},
    )

    assert response.status_code == 422
    assert response.json() == {
        "detail": (
            "Settings 1 and 3 give the same environment (linux-ssh, the default profile with 2 targets), so nothing "
            "was run. Choose settings that differ."
        )
    }


def test_one_scenario_can_be_run_on_each_target_type_to_compare_them(api_client, conn, started_in_turn, example_data):
    save(conn, example_data)  # on linux-basic

    response = compare(
        api_client,
        {"target_template": "linux-basic"},
        {"target_template": "linux-ssh"},
        {"target_template": "linux-ssh", "profile": "lab"},
    )

    assert response.status_code == 201
    runs = response.json()["runs"]
    assert [entry["target_template"] for entry in runs] == ["linux-basic", "linux-ssh", "linux-ssh"]
    (batch,) = started_in_turn
    assert [(plan.run_key, plan.target_template, plan.profile, plan.replicas) for plan in batch] == [
        (runs[0]["run_id"], "linux-basic", "baseline", 1),
        (runs[1]["run_id"], "linux-ssh", "baseline", 1),
        (runs[2]["run_id"], "linux-ssh", "lab", 1),
    ]


def test_comparing_on_a_target_template_that_isnt_a_target_type_is_a_422_and_nothing_is_created(
    api_client, conn, started_in_turn, example_data
):
    save(conn, example_data)

    response = compare(api_client, {"target_template": "linux-ssh"}, {"target_template": "windows"})

    assert response.status_code == 422
    (problem,) = response.json()["detail"]
    assert problem["loc"] == ["body", "settings", 1, "target_template"]
    assert problem["msg"] == f"Unknown target template 'windows'; expected one of: {known_target_types()}"
    assert run_count(conn) == 0
    assert started_in_turn == []


@pytest.mark.parametrize("count", [0, 1, 5])
def test_fewer_than_two_or_more_than_four_settings_are_a_422(api_client, conn, started_in_turn, example_data, count):
    save(conn, example_data)
    settings = [{"profile": profile, "replicas": replicas} for profile in ("baseline", "lab") for replicas in (1, 2, 3)]

    response = compare(api_client, *settings[:count])

    assert response.status_code == 422
    assert run_count(conn) == 0
    assert started_in_turn == []


def test_comparing_a_scenario_that_isnt_approved_is_a_409_and_nothing_is_created(
    api_client, conn, started_in_turn, example_data
):
    save(conn, example_data, approval_status="pending_approval")

    response = compare(api_client, {"profile": "baseline"}, {"profile": "lab"})

    assert response.status_code == 409
    assert run_count(conn) == 0
    assert started_in_turn == []


def test_comparing_an_unknown_scenario_is_a_404(api_client, conn, started_in_turn):
    response = compare(api_client, {"profile": "baseline"}, {"profile": "lab"}, scenario_id="scn-unknown")

    assert response.status_code == 404
    assert started_in_turn == []


def test_runs_to_compare_the_pipeline_cant_take_are_ended_as_error(api_client, conn, example_data):
    save(conn, example_data)

    def cant_start(plans):
        raise RuntimeError("can't start new thread")

    app.dependency_overrides[get_start_pipelines_in_turn] = lambda: cant_start
    try:
        response = compare(api_client, {"profile": "baseline"}, {"profile": "lab"})
    finally:
        app.dependency_overrides.pop(get_start_pipelines_in_turn, None)

    assert response.status_code == 500
    assert response.json() == {"detail": "The runs couldn't be started, so they were ended as error"}
    ended = conn.execute("SELECT status, error_reason FROM ocmer.scenario_executions").fetchall()
    assert ended == [("error", "The run couldn't be started: can't start new thread")] * 2


def test_the_app_carries_runs_to_compare_out_in_turn():
    assert get_start_pipelines_in_turn() is start_pipelines_in_turn


# ---- With the real background step, on saved data.


@pytest.mark.parametrize(("profile", "ends_as"), [("baseline", "failed"), ("lab", "error")])
def test_the_run_is_saved_before_the_pipeline_starts_and_is_carried_out(
    empty_database_url, example_data, docker, lifecycle, monkeypatch, target_type_catalog, profile, ends_as
):
    """The endpoint's own connection saves the run, and the pipeline reads it on another.

    The conn fixture keeps a whole test in one transaction, which hides when things are saved, so
    this runs the endpoint on a database of its own, the way it really runs.
    """
    if ends_as == "error":
        # An environment that can't start. The scenario format only allows the lifecycle's profiles
        # (2.6.1), so the scenario's target type (1.8.1) loses one here.
        linux = target_types.get_target_type("linux-basic")
        others = {name: folder for name, folder in linux.profiles.items() if name != profile}
        target_type_catalog(dataclasses.replace(linux, profiles=others))
    prepare_database(empty_database_url)
    monkeypatch.setattr(settings, "database_url", empty_database_url)
    with psycopg.connect(empty_database_url) as setup:
        save(setup, example_data, environment_config={**example_data["environment_config"], "profile": profile})
    seen_at_start = []
    threads = []

    def start(plan):
        # What another connection sees at the moment the pipeline is started.
        with psycopg.connect(empty_database_url) as other:
            seen_at_start.append(get_run_detail(other, plan.run_key))
        threads.append(start_pipeline(plan, lifecycle))
        return threads[-1]

    app.dependency_overrides[get_start_pipeline] = lambda: start
    try:
        response = TestClient(app).post(f"/api/scenarios/{SCENARIO_ID}/runs")
    finally:
        app.dependency_overrides.pop(get_start_pipeline, None)

    assert response.status_code == 201
    assert [seen.status if seen else None for seen in seen_at_start] == ["pending"]
    threads[0].join(WAIT)
    assert not threads[0].is_alive()
    with psycopg.connect(empty_database_url) as other:
        finished = get_run_detail(other, response.json()["run_id"])
    # The example's test cases have no steps, so a run that gets its environment ends as failed.
    assert finished.status == ends_as
    assert (finished.error_reason is not None) == (ends_as == "error")
    assert finished.cleanup_status == "verified"
    assert docker.containers == {}


def test_runs_to_compare_are_carried_out_one_after_another_and_one_stopped_before_its_turn_is_skipped(
    empty_database_url, example_data, docker, lifecycle, monkeypatch
):
    prepare_database(empty_database_url)
    monkeypatch.setattr(settings, "database_url", empty_database_url)
    with psycopg.connect(empty_database_url) as setup:
        save(setup, example_data)
    threads = []

    def start_in_turn(plans):
        # The second run is stopped while it waits, as the kill switch or the time limit would.
        with psycopg.connect(empty_database_url) as other:
            finish_run(other, plans[1].run_key, "error", error_reason="Stopped while it waited")
        threads.append(start_pipelines_in_turn(plans, lifecycle))
        return threads[-1]

    app.dependency_overrides[get_start_pipelines_in_turn] = lambda: start_in_turn
    try:
        response = TestClient(app).post(
            f"/api/scenarios/{SCENARIO_ID}/runs/compare",
            json={"settings": [{"profile": "baseline"}, {"profile": "lab"}, {"profile": "lab", "replicas": 2}]},
        )
    finally:
        app.dependency_overrides.pop(get_start_pipelines_in_turn, None)

    assert response.status_code == 201
    threads[0].join(WAIT * 2)
    assert not threads[0].is_alive()
    with psycopg.connect(empty_database_url) as other:
        first, stopped, last = (get_run_detail(other, entry["run_id"]) for entry in response.json()["runs"])
    # The example's test cases have no steps, so a run that gets its environment ends as failed.
    assert (first.status, first.cleanup_status, last.status, last.cleanup_status) == ("failed", "verified", "failed", "verified")
    # One after another: the last started after the first had ended.
    assert first.ended_at <= last.started_at
    # The stopped one was never given an environment: only the other two were created.
    assert (stopped.status, stopped.error_reason, stopped.started_at) == ("error", "Stopped while it waited", None)
    created = [command[command.index("-p") + 1] for command, _ in docker.commands if command[1:2] == ["compose"] and "up" in command]
    assert created == [f"ocmer-{first.run_id}", f"ocmer-{last.run_id}"]
    assert last.environment_config["replicas"] == "2"
    assert docker.containers == {}


def test_runs_to_compare_on_two_target_types_each_get_targets_of_their_type(
    empty_database_url, example_data, docker, lifecycle, monkeypatch
):
    """From the request to what Docker is asked for: each run's targets are its own type's image (1.8.1)."""
    prepare_database(empty_database_url)
    monkeypatch.setattr(settings, "database_url", empty_database_url)
    with psycopg.connect(empty_database_url) as setup:
        save(setup, example_data)  # on linux-basic
    threads = []

    def start_in_turn(plans):
        threads.append(start_pipelines_in_turn(plans, lifecycle))
        return threads[-1]

    app.dependency_overrides[get_start_pipelines_in_turn] = lambda: start_in_turn
    try:
        response = TestClient(app).post(
            f"/api/scenarios/{SCENARIO_ID}/runs/compare",
            json={"settings": [{"target_template": "linux-basic"}, {"target_template": "linux-ssh"}]},
        )
    finally:
        app.dependency_overrides.pop(get_start_pipelines_in_turn, None)

    assert response.status_code == 201
    threads[0].join(WAIT * 2)
    assert not threads[0].is_alive()
    images = [env["TARGET_IMAGE"] for command, env in docker.commands if command[1:2] == ["compose"] and "up" in command]
    assert images == [target_types.get_target_type(key).image for key in ("linux-basic", "linux-ssh")]
    with psycopg.connect(empty_database_url) as other:
        basic, ssh = (get_run_detail(other, entry["run_id"]) for entry in response.json()["runs"])
    assert (basic.target_template, ssh.target_template) == ("linux-basic", "linux-ssh")
    # The example's test cases have no steps, so a run that gets its environment ends as failed.
    assert (basic.status, basic.cleanup_status, ssh.status, ssh.cleanup_status) == ("failed", "verified", "failed", "verified")
    assert docker.containers == {}

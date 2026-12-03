"""The run pipeline (5.14.1): a pending run is carried to its end and its environment is removed.

The real DockerComposeRangeLifecycle runs here against a fake Docker (the docker and lifecycle
fixtures in conftest.py), so creating, starting, removing and checking an environment are the
lifecycle's own steps, without Docker.

Needs a running PostgreSQL (see README). Skipped if it can't connect.
"""

import json
import sys
import threading
import time
from pathlib import Path

import psycopg
import pytest

from conftest import DAEMON_DOWN
from ocmer.api.schemas.scenarios import Scenario
from ocmer.api.schemas.scenarios import TestStep as Step  # not "TestStep", or pytest takes it for tests
from ocmer.config import settings
from ocmer.db import runs as run_records
from ocmer.db.run_queries import get_run_detail
from ocmer.db.runs import (
    STALE_KILL_SECONDS,
    InvalidRunTransition,
    build_test_plan,
    claim_kill,
    finish_kill,
    let_go_of_run,
    mark_run_started,
    overall_result,
    provision_environment,
    record_test_result,
    release_kill,
    run_scenario,
    try_hold_run,
)
from ocmer.db.scenarios import save_scenario
from ocmer.db.setup import prepare_database
from ocmer.services import run_pipeline as pipeline
from ocmer.services.attack_footprint_repository import get_stored_attack_footprint
from ocmer.services.environment_collection import RunEnvironmentCollector
from ocmer.services.environment_event_log import EnvironmentEventLog
from ocmer.services.environment_events import ResourceObservationEvent, TargetIdentityEvent, TargetResponseEvent
from ocmer.services.event_log import read_events
from ocmer.services.kill_switch import Cleanup, TeardownUnavailable, tear_down_run
from ocmer.services.range_lifecycle import RangeOperationError
from ocmer.services.step_execution import StepRun
from ocmer.services.stuck_runs import stop_run, stop_runs_past_their_time_limit, time_limit_reason

# The Evaluation Framework (Epic 4) is a top-level package outside the backend.
PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from evaluation.run_evaluation import evaluate_run  # noqa: E402

RUN = "run-0001"
PROJECT = f"ocmer-{RUN}"
CONTAINER = f"{PROJECT}-linux-target-1"
NETWORK = f"{PROJECT}-network"
# How long a test waits for the background pipeline before failing, in seconds.
WAIT = 20


@pytest.fixture
def scenario_id(conn, example_data):
    """The example scenario, saved and approved."""
    save_scenario(conn, Scenario.model_validate(example_data))
    return example_data["scenario_id"]


@pytest.fixture
def plan(conn, scenario_id):
    """A pending run of the example scenario, with its test plan."""
    return build_test_plan(conn, scenario_id, run_key=RUN)


def the_run(conn):
    return get_run_detail(conn, RUN)


def pass_every_test_case(conn, plan, environment, look=None):
    """Stands in for executing the test cases (2.6.3): every test case executes and passes."""
    for case in plan.scenario.test_cases:
        record_test_result(conn, plan.run_key, case.test_case_id, "pass")


def kill(conn, *, finish=True):
    """What the kill endpoint does to the run record: claim the kill, then finish it. Returns the claim."""
    claim = claim_kill(conn, RUN, "operator", "Taking too long")
    if finish:
        # The kill found nothing left of the environment.
        finish_kill(conn, RUN, claim, "verified")
    return claim


def age_claim(conn, seconds=STALE_KILL_SECONDS + 1):
    """Make the run's kill claim this much older, as if its request had never finished."""
    conn.execute(
        "UPDATE ocmer.scenario_executions SET killed_at = killed_at - make_interval(secs => %s)"
        " WHERE run_key = %s",
        (seconds, RUN),
    )


@pytest.fixture
def while_killing(monkeypatch):
    """What happens while the pipeline waits out a kill: each pause runs the next of these functions."""
    steps = []

    def pause(seconds):
        assert steps, "the pipeline waited for a kill longer than the test expected"
        steps.pop(0)()

    monkeypatch.setattr(run_records, "_pause_while_killing", pause)
    return steps


# ---- A run that goes well.


def test_a_run_is_carried_from_pending_to_its_result_and_its_environment_removed(
    conn, plan, docker, lifecycle, monkeypatch
):
    seen = {}

    def execute(conn, plan, environment, look=None):
        seen["run"] = the_run(conn)
        seen["environment"] = environment
        seen["containers"] = dict(docker.containers)
        pass_every_test_case(conn, plan, environment)

    monkeypatch.setattr(pipeline, "execute_test_cases", execute)

    pipeline.run_pipeline(conn, plan, lifecycle)

    # While the test cases executed, the environment was up under the run's ID and the run was running.
    assert seen["run"].status == "running"
    assert seen["run"].started_at is not None
    assert (seen["environment"]["range_id"], seen["environment"]["status"]) == (RUN, "running")
    assert seen["containers"] == {CONTAINER: "running"}

    run = the_run(conn)
    assert (run.status, run.error_reason) == ("passed", None)
    assert run.ended_at is not None
    assert [case.result for case in run.test_cases] == ["pass", "pass"]
    # The environment is gone, and the teardown check's result is the run's cleanup result.
    assert docker.containers == {}
    assert docker.networks == set()
    assert (run.cleanup_status, run.cleanup_error) == ("verified", None)


def test_the_environment_is_created_with_the_plans_profile_and_replicas(
    conn, scenario_id, docker, lifecycle, monkeypatch
):
    plan = build_test_plan(conn, scenario_id, run_key=RUN, profile="lab", replicas=2)
    registered = {}

    def read_the_registry(conn, plan, environment, look=None):
        # While the environment exists, the lifecycle's registry says what it was created with.
        registry = json.loads((settings.data_dir / "ranges.json").read_text(encoding="utf-8"))
        registered.update(registry["ranges"][RUN])

    monkeypatch.setattr(pipeline, "execute_test_cases", read_the_registry)

    pipeline.run_pipeline(conn, plan, lifecycle)

    assert (registered["profile"], registered["replicas"]) == ("lab", 2)


# ---- A scenario's tool container (2.6.2).

TOOL = f"{PROJECT}-tool-1"


@pytest.fixture
def tool_scenario_id(conn, example_data):
    """The example scenario with a tool image and a step that runs in it, saved and approved."""
    data = json.loads(json.dumps(example_data))
    data["scenario_id"] = "scn-with-tool"
    data["scenario_name"] = "Example with a tool"
    data["environment_config"] = {**data["environment_config"], "tool_image": "alpine:3.20"}
    data["test_cases"][0]["steps"] = [
        {
            "action_type": "CLI_COMMAND",
            "command": "ping -c 1 -W 2 linux-target",
            "expected_exit_code": 0,
            "run_in": "tool",
        },
        {"action_type": "CLI_COMMAND", "command": "test -d /target-data", "expected_exit_code": 0},
    ]
    save_scenario(conn, Scenario.model_validate(data))
    return data["scenario_id"]


def test_a_tool_image_gets_a_tool_container_that_the_steps_can_use_and_the_teardown_removes(
    conn, tool_scenario_id, docker, lifecycle, monkeypatch
):
    """2.6.2 AC1: the run's tool container is on its network while the test cases execute, and goes with it."""
    plan = build_test_plan(conn, tool_scenario_id, run_key=RUN)
    seen = {}

    def look(conn, plan, environment, look=None):
        seen["steps"] = [pipeline.containers_for_step(environment, step) for step in plan.scenario.test_cases[0].steps]
        seen["running"] = dict(docker.containers)
        pass_every_test_case(conn, plan, environment)

    monkeypatch.setattr(pipeline, "execute_test_cases", look)

    pipeline.run_pipeline(conn, plan, lifecycle)

    assert plan.tool_image == "alpine:3.20"
    assert seen["running"] == {CONTAINER: "running", TOOL: "running"}
    # The first step runs in the tool, the second in the target.
    assert seen["steps"] == [[TOOL], [CONTAINER]]
    # The run's record keeps the image with its other settings, and the tool container went with the targets.
    run = the_run(conn)
    assert run.environment_config["tool_image"] == "alpine:3.20"
    assert docker.containers == {}
    assert (run.status, run.cleanup_status) == ("passed", "verified")


def test_without_a_tool_image_no_tool_container_is_created(conn, example_data, docker, lifecycle, monkeypatch):
    """2.6.2 AC3: a scenario with no tool image gets no tool container, and its steps run in the target."""
    data = json.loads(json.dumps(example_data))
    data["test_cases"][0]["steps"] = [
        {"action_type": "CLI_COMMAND", "command": "test -d /target-data", "expected_exit_code": 0},
        {"action_type": "CLI_COMMAND", "command": "true", "expected_exit_code": 0, "run_in": "target"},
    ]
    save_scenario(conn, Scenario.model_validate(data))
    plan = build_test_plan(conn, data["scenario_id"], run_key=RUN)
    seen = {}

    def look(conn, plan, environment, look=None):
        seen["steps"] = [pipeline.containers_for_step(environment, step) for step in plan.scenario.test_cases[0].steps]
        seen["containers"] = [entry["name"] for entry in environment["containers"]]

    monkeypatch.setattr(pipeline, "execute_test_cases", look)

    pipeline.run_pipeline(conn, plan, lifecycle)

    assert plan.tool_image is None
    assert seen["containers"] == [CONTAINER]
    assert seen["steps"] == [[CONTAINER], [CONTAINER]]


def test_a_tool_image_that_cant_be_downloaded_ends_the_run_as_error_with_the_reason(
    conn, tool_scenario_id, docker, lifecycle
):
    docker.missing_images.add("alpine:3.20")
    docker.fail.add("pull")
    plan = build_test_plan(conn, tool_scenario_id, run_key=RUN)

    pipeline.run_pipeline(conn, plan, lifecycle)

    run = the_run(conn)
    assert run.status == "error"
    assert run.error_reason.startswith(
        "The environment couldn't be created: creation of range 'run-0001' failed before anything was created: "
        "its tool image 'alpine:3.20' isn't on this computer and couldn't be downloaded."
    )
    assert run.cleanup_status == "verified"


def test_where_a_step_runs():
    environment = {
        "containers": [
            {"name": CONTAINER, "status": "running", "role": "target"},
            {"name": f"{PROJECT}-linux-target-2", "status": "running", "role": "target"},
            {"name": TOOL, "status": "running", "role": "tool"},
        ]
    }
    tool_step = Step(action_type="CLI_COMMAND", command="nc -z linux-target 22", expected_exit_code=1, run_in="tool")
    target_step = Step(action_type="CLI_COMMAND", command="true", expected_exit_code=0)

    assert pipeline.containers_for_step(environment, tool_step) == [TOOL]
    assert pipeline.containers_for_step(environment, target_step) == [CONTAINER, f"{PROJECT}-linux-target-2"]
    # A report without roles, from before the tool container, is all targets.
    assert pipeline.containers_for_step({"containers": [{"name": CONTAINER, "status": "running"}]}, target_step) == [
        CONTAINER
    ]
    assert pipeline.containers_for_step({"containers": [{"name": CONTAINER, "status": "running"}]}, tool_step) == []


# ---- Executing the test cases (2.6.3), with the docker fixture's fake running each step.


@pytest.fixture
def steps_scenario_id(conn, example_data):
    """The example scenario with steps, saved and approved: two checks of the target, then a key that mustn't exist."""
    data = json.loads(json.dumps(example_data))
    data["scenario_id"] = "scn-with-steps"
    data["scenario_name"] = "Example with steps"
    data["test_cases"][0]["steps"] = [
        {
            "action_type": "CLI_COMMAND",
            "command": "cat /etc/ocmer/config/target.conf",
            "expected_exit_code": 0,
            "expected_output": "profile=baseline",
        },
        {"action_type": "CLI_COMMAND", "command": "test -d /target-data", "expected_exit_code": 0},
    ]
    data["test_cases"][1]["steps"] = [
        {"action_type": "CLI_COMMAND", "command": "test -e /root/.ssh/id_rsa", "expected_exit_code": 1},
    ]
    save_scenario(conn, Scenario.model_validate(data))
    return data["scenario_id"]


def test_each_test_case_is_executed_with_its_result_what_was_observed_and_how_long_it_took(
    conn, steps_scenario_id, docker, lifecycle
):
    """2.6.3 AC1 and AC3: the steps run in the target, each test case's result is on the run, and a
    failing one doesn't stop the next."""
    docker.steps["cat /etc/ocmer/config/target.conf"] = StepRun(exit_code=0, stdout="profile=baseline\n", seconds=0.3)
    docker.steps["test -e /root/.ssh/id_rsa"] = StepRun(exit_code=0, seconds=0.2)  # the key is there
    plan = build_test_plan(conn, steps_scenario_id, run_key=RUN)

    pipeline.run_pipeline(conn, plan, lifecycle)

    run = the_run(conn)
    assert run.status == "failed"
    first, second = run.test_cases
    assert (first.result, first.duration_seconds) == ("pass", 0.4)
    assert first.actual_outcome.startswith(f"Step 1 of 2, in target {CONTAINER}: cat /etc/ocmer/config/target.conf\n")
    assert second.result == "fail"
    assert "Failed: ended with exit code 0, expected 1 (0.2 s)." in second.actual_outcome
    assert docker.steps_run == [
        (CONTAINER, "cat /etc/ocmer/config/target.conf"),
        (CONTAINER, "test -d /target-data"),
        (CONTAINER, "test -e /root/.ssh/id_rsa"),
    ]
    # 2.6.3 AC2: each step is on the run's page as an attacker event of its test case.
    assert [(event.action, event.test_case_id) for event in read_events(RUN)] == [
        ("command_execution", "tc-01"),
        ("command_execution", "tc-01"),
        ("command_execution", "tc-02"),
    ]
    assert (run.cleanup_status, docker.containers) == ("verified", {})


def test_each_test_case_that_ran_gets_a_look_of_its_own_so_its_footprint_can_be_complete(
    conn, steps_scenario_id, docker, lifecycle
):
    """The targets are looked at after each test case, tagged with its ID, so the attack footprint pairs
    each test case's commands with what was seen right after them (Epic 4.7.2 and 4.8.3)."""
    docker.steps["cat /etc/ocmer/config/target.conf"] = StepRun(exit_code=0, stdout="profile=baseline\n")
    docker.steps["test -e /root/.ssh/id_rsa"] = StepRun(exit_code=0)  # the key is there: tc-02 fails

    pipeline.run_pipeline(conn, build_test_plan(conn, steps_scenario_id, run_key=RUN), lifecycle)

    events = EnvironmentEventLog(RUN).read()
    # The first look, one for each test case, and the last.
    assert [event.test_case_id for event in events if isinstance(event, TargetResponseEvent)] == [
        None, "tc-01", "tc-02", None,
    ]
    stored = get_stored_attack_footprint(conn, RUN)
    # Passed or failed, each test case has its commands paired with its own look, so the footprint
    # is complete.
    assert (stored.run_status, stored.telemetry_status, stored.missing_evidence) == ("failed", "complete", [])
    assert [(case.test_case_id, case.evidence_status) for case in stored.test_cases] == [
        ("tc-01", "complete"), ("tc-02", "complete"),
    ]


def test_a_run_whose_steps_all_pass_passes(conn, steps_scenario_id, docker, lifecycle):
    docker.steps["cat /etc/ocmer/config/target.conf"] = StepRun(exit_code=0, stdout="profile=baseline\n")
    docker.steps["test -e /root/.ssh/id_rsa"] = StepRun(exit_code=1)

    pipeline.run_pipeline(conn, build_test_plan(conn, steps_scenario_id, run_key=RUN), lifecycle)

    assert the_run(conn).status == "passed"


def test_a_run_of_test_cases_without_steps_records_each_as_not_run_with_the_reason(conn, plan, docker, lifecycle):
    """2.6.3 AC4."""
    pipeline.run_pipeline(conn, plan, lifecycle)

    run = the_run(conn)
    assert [(case.result, case.actual_outcome) for case in run.test_cases] == [
        ("not_run", "No steps, so it wasn't run."),
        ("not_run", "No steps, so it wasn't run."),
    ]
    assert run.status == "failed"
    assert docker.steps_run == []


@pytest.fixture
def example_with_steps(example_data):
    """The example scenario, before saved_plan saves it, with a quick step and then one that waits."""
    example_data["test_cases"][0]["steps"] = [
        {"action_type": "CLI_COMMAND", "command": "cat /etc/ocmer/config/target.conf", "expected_exit_code": 0}
    ]
    example_data["test_cases"][1]["steps"] = [
        {"action_type": "CLI_COMMAND", "command": "sleep 120", "expected_exit_code": 0, "timeout_seconds": 300}
    ]
    return example_data


def test_a_step_in_progress_is_ended_by_the_kill_and_its_test_case_recorded_as_not_run(
    example_with_steps, saved_plan, empty_database_url, docker, lifecycle, kill_endpoint
):
    started = threading.Event()

    def until_the_target_goes(container, step):
        started.set()
        wait_for(lambda: container not in docker.containers, "the kill to remove the target")
        return StepRun(exit_code=137, seconds=1.0)  # as docker exec reports a command its container's removal ended

    docker.steps["sleep 120"] = until_the_target_goes

    thread = pipeline.start_pipeline(saved_plan, lifecycle)
    assert started.wait(WAIT)
    response = kill_endpoint()
    thread.join(WAIT)

    assert (response.status_code, response.json()["status"]) == (202, "killed")
    assert not thread.is_alive()
    run = read_run(empty_database_url)
    assert [case.result for case in run.test_cases] == ["pass", "not_run"]
    # The step was carried out, so it's on the run's page, though its result was refused.
    assert [event.test_case_id for event in read_events(RUN)] == ["tc-01", "tc-02"]
    assert (run.cleanup_status, docker.containers, docker.networks) == ("verified", {}, set())


def test_with_no_test_case_executed_the_run_ends_as_failed(conn, plan, docker, lifecycle, monkeypatch):
    # As when no test case has steps: none executes, so none passes.
    monkeypatch.setattr(pipeline, "execute_test_cases", lambda conn, plan, environment, look=None: None)

    pipeline.run_pipeline(conn, plan, lifecycle)

    run = the_run(conn)
    assert run.status == "failed"
    assert [case.result for case in run.test_cases] == ["not_run", "not_run"]
    assert run.cleanup_status == "verified"


@pytest.mark.parametrize(
    "results",
    [
        ("pass", "pass"),
        ("pass", "fail"),
        ("fail", "pass"),
        ("pass", "error"),
        ("pass", "not_run"),
        ("pass", None),  # the second test case never executed
        (None, None),
    ],
)
def test_the_overall_result_is_the_evaluation_frameworks(conn, plan, results):
    # evaluate_run (4.1) can't be imported by the backend, so overall_result applies its rule to the
    # saved results. This keeps the two from drifting apart.
    evaluation_status = {"pass": "PASS", "fail": "FAIL", "error": "INTERRUPTED"}
    test_case_ids = [case.test_case_id for case in plan.scenario.test_cases]
    mark_run_started(conn, RUN)
    evaluated = []
    for test_case_id, result in zip(test_case_ids, results):
        if result is not None:
            record_test_result(conn, RUN, test_case_id, result)
        if result in evaluation_status:
            evaluated.append({"testRunId": RUN, "testCaseId": test_case_id, "status": evaluation_status[result]})

    expected = evaluate_run(RUN, test_case_ids, evaluated, {})["status"]

    assert overall_result(conn, RUN) == expected
    assert expected == ("passed" if results == ("pass", "pass") else "failed")


def test_a_run_without_test_cases_cant_pass(conn, plan):
    conn.execute(
        "DELETE FROM ocmer.execution_test_results r USING ocmer.scenario_executions e"
        " WHERE e.execution_id = r.execution_id AND e.run_key = %s",
        (RUN,),
    )

    assert overall_result(conn, RUN) == "failed"
    assert evaluate_run(RUN, [], [], {})["status"] == "failed"


# ---- The environment can't be created or started.


def test_an_environment_that_cant_be_created_ends_the_run_as_error_with_the_reason(conn, plan, docker, lifecycle):
    docker.fail.add("compose up")

    pipeline.run_pipeline(conn, plan, lifecycle)

    run = the_run(conn)
    assert run.status == "error"
    assert run.error_reason.startswith(f"The environment couldn't be created: creation of range {RUN!r} failed")
    assert DAEMON_DOWN in run.error_reason  # Docker's own words, which the lifecycle puts last
    assert "\n" not in run.error_reason
    assert run.started_at is None
    assert [case.result for case in run.test_cases] == ["not_run", "not_run"]
    assert docker.containers == {}
    assert run.cleanup_status == "verified"


def test_an_environment_that_cant_be_started_is_removed(conn, plan, docker, lifecycle):
    docker.fail.add("start")

    pipeline.run_pipeline(conn, plan, lifecycle)

    run = the_run(conn)
    assert run.status == "error"
    assert run.error_reason.startswith(f"The environment couldn't be started: startup of range {RUN!r} failed")
    assert DAEMON_DOWN in run.error_reason
    # The lifecycle leaves a failed start's environment in place, stopped. The pipeline removes it.
    assert docker.containers == {}
    assert docker.networks == set()
    assert (run.cleanup_status, run.cleanup_error) == ("verified", None)


def test_a_request_the_lifecycle_refuses_is_the_reason_as_it_is(conn, scenario_id, docker, lifecycle):
    plan = build_test_plan(conn, scenario_id, run_key=RUN, profile="no-such-profile")

    pipeline.run_pipeline(conn, plan, lifecycle)

    run = the_run(conn)
    assert run.status == "error"
    assert run.error_reason == (
        "The environment couldn't be created: unknown profile 'no-such-profile'; "
        "expected one of: baseline, default, lab"
    )
    assert run.cleanup_status == "verified"


def test_an_environment_that_was_already_there_is_not_removed(conn, plan, docker, lifecycle):
    # Something else already uses this run's ID, for example a range created by hand.
    docker.containers[CONTAINER] = "running"
    docker.networks.add(NETWORK)

    pipeline.run_pipeline(conn, plan, lifecycle)

    run = the_run(conn)
    assert run.status == "error"
    assert run.error_reason == (
        f"The environment couldn't be created: a range with range_id {RUN!r} already exists"
    )
    assert docker.containers == {CONTAINER: "running"}
    assert docker.networks == {NETWORK}
    assert not {"rm", "network rm"} & {name for name, _ in docker.calls}
    assert (run.cleanup_status, run.cleanup_error) == (
        "failed",
        f"Left in place, because it was there before this run: container {CONTAINER}, network {NETWORK}.",
    )


def test_a_lifecycle_that_cant_be_set_up_ends_the_run_as_error(conn, plan, tmp_path, monkeypatch):
    # For example, the backend was started without the repository's files.
    monkeypatch.setattr(settings, "compose_file", tmp_path / "compose.yaml")
    monkeypatch.setattr(pipeline, "setup_lifecycle_logging", lambda: None)
    # The run's attack footprint is saved there, not in the repository's data folder (4.8.3).
    monkeypatch.setattr(settings, "data_dir", tmp_path)

    pipeline.run_pipeline(conn, plan)

    run = the_run(conn)
    assert run.status == "error"
    assert run.error_reason.startswith("The environment couldn't be created: Compose file not found")
    assert run.cleanup_status == "failed"
    assert run.cleanup_error.startswith("The teardown couldn't be checked: Compose file not found")
    stored = get_stored_attack_footprint(conn, RUN)
    assert (stored.run_status, stored.cleanup_status, stored.telemetry_status) == ("error", "failed", "incomplete")


def test_without_the_pipeline_a_failed_start_saves_the_reason_and_leaves_the_environment(
    conn, scenario_id, docker, lifecycle
):
    # run_scenario (2.3.3) hands the environment over as it is, so nothing removes it here.
    docker.fail.add("start")

    with pytest.raises(RangeOperationError, match="was rolled back"):
        run_scenario(conn, scenario_id, lifecycle=lifecycle, run_key=RUN, start=True)

    run = the_run(conn)
    assert run.status == "error"
    assert run.error_reason.startswith("The environment couldn't be started: ")
    assert docker.containers == {CONTAINER: "created"}
    assert run.cleanup_status is None


# ---- Teardown.


def test_what_the_teardown_leaves_behind_is_the_cleanup_result(conn, plan, docker, lifecycle, monkeypatch):
    monkeypatch.setattr(pipeline, "execute_test_cases", pass_every_test_case)
    docker.fail.add("rm")  # the container can't be removed

    pipeline.run_pipeline(conn, plan, lifecycle)

    run = the_run(conn)
    assert run.status == "passed"  # how the run turned out doesn't depend on its cleanup
    assert (run.cleanup_status, run.cleanup_error) == (
        "failed",
        f"Still present after teardown: container {CONTAINER}.",
    )


def test_a_teardown_that_cant_be_checked_is_not_recorded_as_verified(conn, plan, docker, lifecycle, monkeypatch):
    def docker_stops_answering(conn, plan, environment, look=None):
        docker.fail.update({"ps", "network ls", "rm", "network rm"})

    monkeypatch.setattr(pipeline, "execute_test_cases", docker_stops_answering)

    pipeline.run_pipeline(conn, plan, lifecycle)

    run = the_run(conn)
    assert run.status == "failed"
    assert run.cleanup_status == "failed"
    assert run.cleanup_error.startswith("The teardown couldn't be checked: command failed: docker ps")
    assert DAEMON_DOWN in run.cleanup_error


def test_a_run_with_nothing_left_is_only_checked(docker, lifecycle):
    # For example, its environment was never created, or a kill already removed it.
    assert pipeline.tear_down_environment(RUN, lifecycle) == Cleanup("verified")

    assert [name for name, _ in docker.calls] == ["ps", "network ls"]


# ---- An operator kills the run meanwhile.


@pytest.mark.parametrize("kill_ends", ["at once", "while the pipeline waits", "never"])
def test_a_kill_while_the_environment_is_created_stops_the_run_and_removes_what_was_created(
    conn, plan, docker, lifecycle, monkeypatch, while_killing, kill_ends
):
    executed = []
    monkeypatch.setattr(pipeline, "execute_test_cases", lambda *args, **kwargs: executed.append(args))
    claim = {}

    def kill_arrives():
        # The kill arrives as Docker starts creating the environment, so it finds nothing to remove.
        claim["claim"] = kill(conn, finish=kill_ends == "at once")

    docker.after["compose up"] = kill_arrives
    if kill_ends == "while the pipeline waits":
        while_killing.append(lambda: finish_kill(conn, RUN, claim["claim"], "verified"))
    elif kill_ends == "never":
        # Its request never finishes, so after a minute the pipeline finishes the kill itself.
        while_killing.append(lambda: age_claim(conn))

    pipeline.run_pipeline(conn, plan, lifecycle)

    run = the_run(conn)
    assert while_killing == []
    assert executed == []
    assert run.status == "killed"
    assert (run.killed_by, run.kill_reason) == ("operator", "Taking too long")
    assert run.started_at is None
    assert run.error_reason is None
    # The environment the pipeline created after the kill looked is gone too.
    assert docker.containers == {}
    assert docker.networks == set()
    assert run.cleanup_status == "verified"


def test_the_pipeline_doesnt_tear_down_while_a_kill_is_in_progress(
    conn, plan, docker, lifecycle, monkeypatch, while_killing
):
    claim = {}

    def killed_between_test_cases(conn, plan, environment, look=None):
        record_test_result(conn, RUN, "tc-01", "pass")
        claim["claim"] = kill(conn, finish=False)
        record_test_result(conn, RUN, "tc-02", "pass")  # refused while the kill is in progress

    def the_kill_tears_down_and_finishes():
        # While the pipeline waits, only the kill removes anything.
        assert [name for name, _ in docker.calls if name in ("rm", "network rm")] == []
        docker.containers.clear()
        docker.networks.clear()
        finish_kill(conn, RUN, claim["claim"], "verified")

    monkeypatch.setattr(pipeline, "execute_test_cases", killed_between_test_cases)
    while_killing.append(the_kill_tears_down_and_finishes)

    pipeline.run_pipeline(conn, plan, lifecycle)

    run = the_run(conn)
    assert while_killing == []
    assert run.status == "killed"
    assert [case.result for case in run.test_cases] == ["pass", "not_run"]
    # The pipeline only checked what the kill had left: nothing.
    assert [name for name, _ in docker.calls if name in ("rm", "network rm")] == []
    assert run.cleanup_status == "verified"


@pytest.mark.parametrize("kill_arrives", ["while starting", "while executing", "while finishing"])
def test_a_kill_that_fails_lets_the_run_carry_on(conn, plan, docker, lifecycle, monkeypatch, while_killing, kill_arrives):
    claim = {}
    executed = []

    def claimed():
        claim["claim"] = kill(conn, finish=False)

    def execute(conn, plan, environment, look=None):
        executed.append([case.test_case_id for case in plan.scenario.test_cases])
        for case in plan.scenario.test_cases:
            if kill_arrives == "while executing" and case.test_case_id == "tc-02" and len(executed) == 1:
                claimed()
            record_test_result(conn, RUN, case.test_case_id, "pass")
        if kill_arrives == "while finishing":
            claimed()

    if kill_arrives == "while starting":
        docker.after["start"] = claimed
    monkeypatch.setattr(pipeline, "execute_test_cases", execute)
    # The kill can't stop the environment (502), so it's released and the run is active again.
    while_killing.append(lambda: release_kill(conn, RUN, claim["claim"]))

    pipeline.run_pipeline(conn, plan, lifecycle)

    run = the_run(conn)
    assert while_killing == []
    assert (run.status, run.killed_by, run.killed_at) == ("passed", None, None)
    assert [case.result for case in run.test_cases] == ["pass", "pass"]
    # A refused result is tried again: only the test cases with no result yet are executed again.
    if kill_arrives == "while executing":
        assert executed == [["tc-01", "tc-02"], ["tc-02"]]
    else:
        assert executed == [["tc-01", "tc-02"]]
    assert run.cleanup_status == "verified"


def test_a_step_cut_short_by_the_kill_is_recorded_as_not_run(conn, plan, docker, lifecycle, monkeypatch, while_killing):
    claim = {}

    def execute(conn, plan, environment, look=None):
        record_test_result(conn, RUN, "tc-01", "pass")
        claim["claim"] = kill(conn, finish=False)
        # The kill removes the target, which ends the step running in it, and the step looks failed.
        docker.containers.clear()
        docker.networks.clear()
        record_test_result(conn, RUN, "tc-02", "fail", actual_outcome="exit status 137")

    monkeypatch.setattr(pipeline, "execute_test_cases", execute)
    while_killing.append(lambda: finish_kill(conn, RUN, claim["claim"], "verified"))

    pipeline.run_pipeline(conn, plan, lifecycle)

    run = the_run(conn)
    assert run.status == "killed"
    assert [(case.result, case.actual_outcome) for case in run.test_cases] == [("pass", None), ("not_run", None)]


@pytest.mark.parametrize("kill_ends", ["finished", "released"])
def test_a_failure_while_a_kill_is_in_progress_waits_for_the_kill(
    conn, plan, docker, lifecycle, monkeypatch, while_killing, kill_ends
):
    claim = {}

    def fails_during_a_kill(conn, plan, environment, look=None):
        claim["claim"] = kill(conn, finish=False)
        raise RuntimeError("no route to the target")

    monkeypatch.setattr(pipeline, "execute_test_cases", fails_during_a_kill)
    if kill_ends == "finished":
        while_killing.append(lambda: finish_kill(conn, RUN, claim["claim"], "verified"))
    else:
        while_killing.append(lambda: release_kill(conn, RUN, claim["claim"]))

    with pytest.raises(RuntimeError):
        pipeline.run_pipeline(conn, plan, lifecycle)

    run = the_run(conn)
    if kill_ends == "finished":
        assert (run.status, run.error_reason, run.killed_by) == ("killed", None, "operator")
    else:
        # Not left running with nothing carrying it out.
        assert (run.status, run.killed_by) == ("error", None)
        assert run.error_reason == "The run stopped before it could finish (RuntimeError): no route to the target"
    assert run.cleanup_status == "verified"


def test_a_failed_creation_is_recorded_once_a_kill_in_progress_fails(
    conn, plan, docker, lifecycle, while_killing
):
    claim = {}
    docker.fail.add("compose up")
    docker.after["compose up"] = lambda: claim.update(claim=kill(conn, finish=False))
    while_killing.append(lambda: release_kill(conn, RUN, claim["claim"]))

    pipeline.run_pipeline(conn, plan, lifecycle)

    run = the_run(conn)
    assert (run.status, run.killed_by) == ("error", None)
    assert run.error_reason.startswith("The environment couldn't be created: creation of range")
    assert run.cleanup_status == "verified"


def test_a_kill_while_the_test_cases_execute_stops_the_run(conn, plan, docker, lifecycle, monkeypatch):
    def killed_between_test_cases(conn, plan, environment, look=None):
        record_test_result(conn, RUN, "tc-01", "pass")
        kill(conn)
        record_test_result(conn, RUN, "tc-02", "pass")  # refused, since the run is killed

    monkeypatch.setattr(pipeline, "execute_test_cases", killed_between_test_cases)

    pipeline.run_pipeline(conn, plan, lifecycle)

    run = the_run(conn)
    assert run.status == "killed"
    assert [case.result for case in run.test_cases] == ["pass", "not_run"]
    assert run.error_reason is None
    assert docker.containers == {}
    assert run.cleanup_status == "verified"


def test_a_provisioning_failure_after_a_kill_keeps_the_kill_record(conn, plan, docker, lifecycle):
    docker.fail.add("compose up")
    docker.after["compose up"] = lambda: kill(conn)

    # The lifecycle's error is the one raised, not the refused change to a killed run.
    with pytest.raises(RangeOperationError, match="failed and was rolled back"):
        provision_environment(conn, plan, lifecycle)

    run = the_run(conn)
    assert (run.status, run.error_reason) == ("killed", None)


# ---- Something unexpected.


@pytest.mark.parametrize(
    ("failure", "reason"),
    [
        (
            RuntimeError("the target\n  refused the connection"),
            "The run stopped before it could finish (RuntimeError): the target refused the connection",
        ),
        (KeyboardInterrupt(), "The run stopped before it could finish (KeyboardInterrupt)"),
    ],
)
def test_an_unexpected_failure_ends_the_run_as_error_and_still_cleans_up(
    conn, plan, docker, lifecycle, monkeypatch, failure, reason
):
    def fails(conn, plan, environment, look=None):
        raise failure

    monkeypatch.setattr(pipeline, "execute_test_cases", fails)

    with pytest.raises(type(failure)):
        pipeline.run_pipeline(conn, plan, lifecycle)

    run = the_run(conn)
    assert (run.status, run.error_reason) == ("error", reason)
    assert docker.containers == {}
    assert run.cleanup_status == "verified"


# ---- In the background, as the Run button will start it (5.5.4).


@pytest.fixture
def saved_plan(empty_database_url, example_data, monkeypatch):
    """A pending run saved in a database of its own, as a request leaves it for the pipeline.

    The conn fixture keeps a whole test in one transaction, which another connection can't see
    into, so the background pipeline's own connection needs the run really saved.
    """
    prepare_database(empty_database_url)
    monkeypatch.setattr(settings, "database_url", empty_database_url)
    with psycopg.connect(empty_database_url) as setup:
        save_scenario(setup, example_data)
        return build_test_plan(setup, example_data["scenario_id"], run_key=RUN)


def read_run(database_url):
    with psycopg.connect(database_url) as other:
        return get_run_detail(other, RUN)


def test_the_pipeline_runs_in_the_background_on_a_connection_of_its_own(
    saved_plan, empty_database_url, docker, lifecycle, monkeypatch
):
    recorded, carry_on = threading.Event(), threading.Event()

    def execute(conn, plan, environment, look=None):
        conn.execute("SELECT 1")  # a read outside a transaction mustn't hold back what is saved after it
        record_test_result(conn, RUN, "tc-01", "pass")
        recorded.set()
        assert carry_on.wait(WAIT)
        record_test_result(conn, RUN, "tc-02", "pass")

    monkeypatch.setattr(pipeline, "execute_test_cases", execute)

    thread = pipeline.start_pipeline(saved_plan, lifecycle)

    # start_pipeline has returned while the run is still being carried out, and another connection,
    # such as the dashboard's, sees each step as it happens.
    assert recorded.wait(WAIT)
    run = read_run(empty_database_url)
    assert run.status == "running"
    assert [case.result for case in run.test_cases] == ["pass", "pending"]
    carry_on.set()
    thread.join(WAIT)
    assert not thread.is_alive()

    run = read_run(empty_database_url)
    assert (run.status, run.cleanup_status) == ("passed", "verified")
    assert docker.containers == {}


def test_a_failure_in_the_background_goes_to_the_log(saved_plan, empty_database_url, docker, lifecycle, monkeypatch):
    def fails(conn, plan, environment, look=None):
        raise RuntimeError("no route to the target")

    logged = []
    monkeypatch.setattr(pipeline, "execute_test_cases", fails)
    monkeypatch.setattr(pipeline.logger, "exception", lambda message, *args: logged.append(message % args))

    thread = pipeline.start_pipeline(saved_plan, lifecycle)
    thread.join(WAIT)

    assert not thread.is_alive()
    assert logged == [f"range_id={RUN} op=pipeline event=crashed"]
    run = read_run(empty_database_url)
    assert run.status == "error"
    assert run.error_reason == "The run stopped before it could finish (RuntimeError): no route to the target"
    assert run.cleanup_status == "verified"


@pytest.fixture
def kill_endpoint(saved_plan, empty_database_url, monkeypatch):
    """POST /api/runs/{run_id}/kill, on the database the background pipeline uses, with its real
    teardown on the fake Docker. The pipeline checks a kill's progress often, so tests are quick."""
    from fastapi.testclient import TestClient

    from ocmer.api.app import app
    from ocmer.api.deps import get_conn

    def connection():
        with psycopg.connect(empty_database_url) as conn:
            yield conn

    monkeypatch.setattr(run_records, "KILL_CHECK_SECONDS", 0.01)
    app.dependency_overrides[get_conn] = connection
    yield lambda: TestClient(app).post(f"/api/runs/{RUN}/kill", json={"reason": "Taking too long"})
    app.dependency_overrides.pop(get_conn, None)


def test_a_step_in_progress_ends_when_the_kill_removes_its_target(
    saved_plan, empty_database_url, docker, lifecycle, kill_endpoint, monkeypatch
):
    ready = threading.Event()
    ended = {}

    def execute(conn, plan, environment, look=None):
        record_test_result(conn, RUN, "tc-01", "pass")
        ready.set()
        # The next step runs in the target, as docker exec does, so it lasts until the target goes.
        wait_for(lambda: CONTAINER not in docker.containers, "the kill to remove the target")
        ended["at"] = time.monotonic()
        record_test_result(conn, RUN, "tc-02", "fail", actual_outcome="exit status 137")  # refused

    monkeypatch.setattr(pipeline, "execute_test_cases", execute)

    thread = pipeline.start_pipeline(saved_plan, lifecycle)
    assert ready.wait(WAIT)
    requested = time.monotonic()
    response = kill_endpoint()
    thread.join(WAIT)

    assert (response.status_code, response.json()["status"]) == (202, "killed")
    assert ended["at"] - requested < 10  # within the kill's time limit (5.4.1)
    assert not thread.is_alive()
    run = read_run(empty_database_url)
    assert (run.status, run.killed_by, run.kill_reason) == ("killed", "operator", "Taking too long")
    assert [case.result for case in run.test_cases] == ["pass", "not_run"]
    assert run.cleanup_status == "verified"
    assert (docker.containers, docker.networks) == ({}, set())


def test_a_kill_that_fails_with_502_lets_the_background_run_carry_on(
    saved_plan, empty_database_url, docker, lifecycle, kill_endpoint, monkeypatch
):
    from ocmer.api.app import app
    from ocmer.api.deps import get_tear_down

    ready, claimed, refused = threading.Event(), threading.Event(), threading.Event()
    executed = []

    def execute(conn, plan, environment, look=None):
        executed.append([case.test_case_id for case in plan.scenario.test_cases])
        if len(executed) > 1:
            pass_every_test_case(conn, plan, environment)
            return
        record_test_result(conn, RUN, "tc-01", "pass")
        ready.set()
        assert claimed.wait(WAIT)
        try:
            record_test_result(conn, RUN, "tc-02", "pass")  # refused while the kill is in progress
        finally:
            refused.set()

    def docker_cant_be_reached(run_id):
        claimed.set()
        assert refused.wait(WAIT)
        raise TeardownUnavailable("Cannot connect to the Docker daemon")

    monkeypatch.setattr(pipeline, "execute_test_cases", execute)
    app.dependency_overrides[get_tear_down] = lambda: docker_cant_be_reached
    try:
        thread = pipeline.start_pipeline(saved_plan, lifecycle)
        assert ready.wait(WAIT)
        response = kill_endpoint()
    finally:
        app.dependency_overrides.pop(get_tear_down, None)
    thread.join(WAIT)

    assert response.status_code == 502
    assert not thread.is_alive()
    # The run is still carried out, as the 502 says, from the test case whose result was refused.
    assert executed == [["tc-01", "tc-02"], ["tc-02"]]
    run = read_run(empty_database_url)
    assert (run.status, run.killed_by) == ("passed", None)
    assert [case.result for case in run.test_cases] == ["pass", "pass"]
    assert run.cleanup_status == "verified"


# ---- Peak CPU and memory (5.14.2).


def stats_calls(docker):
    """How many times the resource monitor has asked Docker for a sample."""
    return sum(1 for name, _ in docker.calls if name == "stats")


def wait_for(condition, what):
    deadline = time.monotonic() + WAIT
    while not condition():
        assert time.monotonic() < deadline, f"timed out waiting for {what}"
        time.sleep(0.01)


@pytest.fixture
def quick_monitor(monkeypatch):
    """The monitor samples one after another instead of a second apart."""
    monkeypatch.setattr(pipeline, "MONITOR_INTERVAL_SECONDS", 0.01)


def usage_in_turn(docker, *usages):
    """Each docker stats call reports the next usage of the run's container, then keeps the last."""
    remaining = list(usages)

    def next_usage():
        docker.usage[CONTAINER] = remaining.pop(0) if len(remaining) > 1 else remaining[0]

    docker.after["stats"] = next_usage


def test_the_runs_peak_cpu_and_memory_are_recorded(conn, plan, docker, lifecycle, monkeypatch, quick_monitor):
    usage_in_turn(
        docker,
        ("20.00%", "64MiB / 15.18GiB"),
        ("150.00%", "32MiB / 15.18GiB"),
        ("40.00%", "128MiB / 15.18GiB"),
    )

    def execute(conn, plan, environment, look=None):
        wait_for(lambda: stats_calls(docker) >= 3, "three samples")
        pass_every_test_case(conn, plan, environment)

    monkeypatch.setattr(pipeline, "execute_test_cases", execute)

    pipeline.run_pipeline(conn, plan, lifecycle)

    run = the_run(conn)
    assert run.status == "passed"
    # The highest of each, though they came from different samples. 150 is one and a half cores.
    assert run.peak_cpu_percent == 150.0
    assert run.peak_memory_mb == pytest.approx(134.218)  # 128 MiB in MB


def test_a_run_whose_test_cases_take_no_time_still_gets_a_measurement(conn, plan, docker, lifecycle, monkeypatch):
    # As with a run whose test cases have no steps: the environment is up for a moment, and a sample takes about
    # 2 seconds on real Docker. The pipeline waits for the one that began when it came up.
    monkeypatch.setattr(pipeline, "execute_test_cases", lambda conn, plan, environment, look=None: None)

    pipeline.run_pipeline(conn, plan, lifecycle)

    run = the_run(conn)
    assert run.status == "failed"
    # A target that only runs sleep, as Docker reports it: no CPU and 412 KiB.
    assert (run.peak_cpu_percent, run.peak_memory_mb) == (0.0, pytest.approx(0.422))


def test_measuring_stops_before_the_run_is_finished(conn, plan, docker, lifecycle, monkeypatch):
    statuses = []
    real_record_metrics = pipeline.record_metrics

    def record_metrics(conn, run_key, **peaks):
        statuses.append(the_run(conn).status)
        real_record_metrics(conn, run_key, **peaks)

    monkeypatch.setattr(pipeline, "record_metrics", record_metrics)
    monkeypatch.setattr(pipeline, "execute_test_cases", pass_every_test_case)

    pipeline.run_pipeline(conn, plan, lifecycle)

    assert statuses == ["running"]
    assert the_run(conn).status == "passed"


def test_a_sample_that_cant_be_taken_leaves_the_run_and_its_measurement_as_they_were(
    conn, plan, docker, lifecycle, monkeypatch, quick_monitor
):
    docker.usage[CONTAINER] = ("30.00%", "100MiB / 15.18GiB")

    def docker_stats_stops_answering():
        if stats_calls(docker) >= 2:
            docker.fail.add("stats")

    docker.after["stats"] = docker_stats_stops_answering

    def execute(conn, plan, environment, look=None):
        wait_for(lambda: stats_calls(docker) >= 4, "samples after the first")
        pass_every_test_case(conn, plan, environment)

    monkeypatch.setattr(pipeline, "execute_test_cases", execute)

    pipeline.run_pipeline(conn, plan, lifecycle)

    run = the_run(conn)
    assert (run.status, run.cleanup_status) == ("passed", "verified")
    assert (run.peak_cpu_percent, run.peak_memory_mb) == (30.0, pytest.approx(104.858))


def test_a_measurement_that_cant_be_saved_doesnt_affect_the_run(conn, plan, docker, lifecycle, monkeypatch):
    def database_unavailable(*args, **kwargs):
        raise psycopg.OperationalError("the database is not reachable")

    logged = []
    monkeypatch.setattr(pipeline, "record_metrics", database_unavailable)
    monkeypatch.setattr(pipeline, "execute_test_cases", pass_every_test_case)
    monkeypatch.setattr(pipeline.logger, "warning", lambda message, *args: logged.append(message % args))

    pipeline.run_pipeline(conn, plan, lifecycle)

    run = the_run(conn)
    assert (run.status, run.cleanup_status) == ("passed", "verified")
    assert run.peak_cpu_percent is None
    assert logged == [f"range_id={RUN} op=pipeline event=peaks_not_saved error=the database is not reachable"]


def test_a_stuck_sample_doesnt_hold_up_the_run(conn, plan, docker, lifecycle, monkeypatch):
    release = threading.Event()
    docker.after["stats"] = lambda: release.wait(WAIT)
    monkeypatch.setattr(pipeline, "MONITOR_STOP_SECONDS", 0.2)
    monkeypatch.setattr(pipeline, "execute_test_cases", pass_every_test_case)
    logged = []
    monkeypatch.setattr(pipeline.logger, "warning", lambda message, *args: logged.append(message % args))

    started = time.monotonic()
    try:
        pipeline.run_pipeline(conn, plan, lifecycle)
    finally:
        release.set()

    assert time.monotonic() - started < 5
    run = the_run(conn)
    assert (run.status, run.cleanup_status) == ("passed", "verified")
    assert run.peak_cpu_percent is None  # its only sample never finished
    assert logged == [f"range_id={RUN} op=pipeline event=sample_unfinished after_seconds=0.2"]


def test_a_killed_runs_peaks_are_kept(conn, plan, docker, lifecycle, monkeypatch, quick_monitor):
    docker.usage[CONTAINER] = ("12.50%", "8MiB / 15.18GiB")

    def killed_after_a_sample(conn, plan, environment, look=None):
        wait_for(lambda: stats_calls(docker) >= 1, "a sample")
        kill(conn)
        record_test_result(conn, RUN, "tc-01", "pass")  # refused, since the run is killed

    monkeypatch.setattr(pipeline, "execute_test_cases", killed_after_a_sample)

    pipeline.run_pipeline(conn, plan, lifecycle)

    run = the_run(conn)
    assert run.status == "killed"
    assert (run.peak_cpu_percent, run.peak_memory_mb) == (12.5, pytest.approx(8.389))


def test_nothing_is_measured_when_the_environment_doesnt_come_up(conn, plan, docker, lifecycle):
    docker.fail.add("compose up")

    pipeline.run_pipeline(conn, plan, lifecycle)

    assert "stats" not in [name for name, _ in docker.calls]
    assert the_run(conn).peak_cpu_percent is None


def test_peaks_are_saved_on_the_run_while_it_is_going(
    saved_plan, empty_database_url, docker, lifecycle, monkeypatch, quick_monitor
):
    docker.usage[CONTAINER] = ("75.00%", "50MiB / 15.18GiB")
    seen = {}

    def execute(conn, plan, environment, look=None):
        # Another connection, such as the dashboard's, sees the peak before the run is finished.
        wait_for(lambda: read_run(empty_database_url).peak_cpu_percent is not None, "the peak on the run")
        seen["run"] = read_run(empty_database_url)
        pass_every_test_case(conn, plan, environment)

    monkeypatch.setattr(pipeline, "execute_test_cases", execute)

    thread = pipeline.start_pipeline(saved_plan, lifecycle)
    thread.join(WAIT)

    assert not thread.is_alive()
    assert seen["run"].status == "running"
    assert (seen["run"].peak_cpu_percent, seen["run"].peak_memory_mb) == (75.0, pytest.approx(52.429))
    assert read_run(empty_database_url).status == "passed"


# ---- From the command line: scripts/run_scenario.py --pipeline.


def run_command(*arguments, conn, lifecycle):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from scripts.run_scenario import main

    return main(list(arguments), conn=conn, lifecycle=lifecycle)


def test_the_run_command_with_pipeline_prints_the_finished_run(conn, scenario_id, docker, lifecycle, capsys):
    code = run_command(scenario_id, "--run-key", RUN, "--pipeline", conn=conn, lifecycle=lifecycle)

    printed = json.loads(capsys.readouterr().out)
    assert code == 0
    # The run as GET /api/runs/{run_id} returns it, and a line saying how it went.
    assert printed == {
        **the_run(conn).model_dump(mode="json"),
        "message": f"Run '{RUN}' for scenario '{scenario_id}' ended as failed; cleanup verified.",
    }
    # The example's test cases have no steps, so none of them runs and the run is failed.
    assert printed["status"] == "failed"
    assert [case["result"] for case in printed["test_cases"]] == ["not_run", "not_run"]
    assert docker.containers == {}


def test_the_run_command_with_pipeline_exits_1_when_the_run_ends_as_error(
    conn, scenario_id, docker, lifecycle, capsys
):
    docker.fail.add("compose up")

    code = run_command(scenario_id, "--run-key", RUN, "--pipeline", conn=conn, lifecycle=lifecycle)

    captured = capsys.readouterr()
    printed = json.loads(captured.out)
    assert code == 1
    assert printed["status"] == "error"
    assert printed["error_reason"] == the_run(conn).error_reason
    assert f"error: run {RUN} ended as error: The environment couldn't be created" in captured.err


def test_the_run_command_with_pipeline_exits_1_when_something_is_left_behind(
    conn, scenario_id, docker, lifecycle, capsys
):
    docker.fail.add("rm")

    code = run_command(scenario_id, "--run-key", RUN, "--pipeline", conn=conn, lifecycle=lifecycle)

    captured = capsys.readouterr()
    assert code == 1
    assert json.loads(captured.out)["cleanup_status"] == "failed"
    assert f"error: cleanup of run {RUN} is failed: Still present after teardown: container {CONTAINER}." in captured.err


def test_the_run_command_with_pipeline_refuses_a_scenario_that_isnt_approved(
    conn, example_data, docker, lifecycle, capsys
):
    save_scenario(conn, Scenario.model_validate(example_data), approval_status="pending_approval")

    code = run_command(example_data["scenario_id"], "--pipeline", conn=conn, lifecycle=lifecycle)

    captured = capsys.readouterr()
    assert code == 1
    assert captured.out == ""
    assert "waiting for approval" in captured.err
    assert conn.execute("SELECT count(*) FROM ocmer.scenario_executions").fetchone()[0] == 0
    assert docker.calls == []


def test_a_scenario_isnt_run_when_the_lifecycle_cant_be_set_up(conn, scenario_id, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "compose_file", tmp_path / "compose.yaml")
    monkeypatch.setattr(pipeline, "setup_lifecycle_logging", lambda: None)

    with pytest.raises(RangeOperationError, match="Compose file not found"):
        pipeline.run_saved_scenario(conn, scenario_id)

    assert conn.execute("SELECT count(*) FROM ocmer.scenario_executions").fetchone()[0] == 0


# ---- Looking at the targets, and the attack footprint (Epic 4.7.2 and 4.8.3, PR 72).


def steps_in_order(monkeypatch):
    """Record when the run starts and finishes, its targets are looked at, and it's torn down."""
    steps = []
    real_capture = RunEnvironmentCollector.capture
    real_started, real_finish = pipeline.mark_run_started, pipeline._finish
    real_tear_down = pipeline.tear_down_environment

    def capture(self, **kwargs):
        steps.append("look")
        return real_capture(self, **kwargs)

    def started(conn, run_key):
        steps.append("start")
        return real_started(conn, run_key)

    def finish(conn, run_key):
        steps.append("finish")
        return real_finish(conn, run_key)

    def tear_down(run_key, lifecycle, **kwargs):
        steps.append("tear down")
        return real_tear_down(run_key, lifecycle, **kwargs)

    monkeypatch.setattr(RunEnvironmentCollector, "capture", capture)
    monkeypatch.setattr(pipeline, "mark_run_started", started)
    monkeypatch.setattr(pipeline, "_finish", finish)
    monkeypatch.setattr(pipeline, "tear_down_environment", tear_down)
    return steps


def test_the_targets_are_looked_at_outside_the_runs_time_and_before_the_teardown(
    conn, plan, docker, lifecycle, monkeypatch
):
    steps = steps_in_order(monkeypatch)
    monkeypatch.setattr(pipeline, "execute_test_cases", pass_every_test_case)

    pipeline.run_pipeline(conn, plan, lifecycle)

    # Neither look is in the run's time, so neither adds to its duration, and the last one is
    # made while the target still exists.
    assert steps == ["look", "start", "finish", "look", "tear down"]
    events = EnvironmentEventLog(RUN).read()
    # First look: the container's state, the OS it reports and a probe. Last look: state and probe.
    assert [type(event) for event in events] == [
        ResourceObservationEvent, TargetIdentityEvent, TargetResponseEvent,
        ResourceObservationEvent, TargetResponseEvent,
    ]
    assert (events[1].observed_os_id, events[1].observed_os_version_id) == ("ubuntu", "24.04")
    assert all(event.target_id == CONTAINER and event.test_case_id is None for event in events)
    assert events[3].change_detected is False
    # The footprint is saved once the cleanup is recorded. Nothing attacked, so it's incomplete.
    stored = get_stored_attack_footprint(conn, RUN)
    assert (stored.run_status, stored.cleanup_status, stored.telemetry_status) == (
        "passed", "verified", "incomplete"
    )
    assert the_run(conn).status == "passed"


@pytest.mark.parametrize("broken", ["setting up", "the first look", "the last look"])
def test_a_collector_that_fails_doesnt_change_the_run(conn, plan, docker, lifecycle, monkeypatch, broken):
    looks = []

    def capture(self, **kwargs):
        looks.append(kwargs)
        if broken == ("the first look" if len(looks) == 1 else "the last look"):
            raise RuntimeError("the collector broke")

    def cant_set_up(*args, **kwargs):
        raise RuntimeError("the collector broke")

    if broken == "setting up":
        monkeypatch.setattr(pipeline, "RunEnvironmentCollector", cant_set_up)
    else:
        monkeypatch.setattr(RunEnvironmentCollector, "capture", capture)
    monkeypatch.setattr(pipeline, "execute_test_cases", pass_every_test_case)

    pipeline.run_pipeline(conn, plan, lifecycle)

    run = the_run(conn)
    assert (run.status, run.error_reason, run.cleanup_status) == ("passed", None, "verified")
    assert docker.containers == {}
    assert get_stored_attack_footprint(conn, RUN).run_status == "passed"


def test_after_a_kill_the_targets_arent_looked_at_once_the_kill_removed_them(
    conn, plan, docker, lifecycle, monkeypatch
):
    def killed_while_executing(conn, plan, environment, look=None):
        record_test_result(conn, RUN, "tc-01", "pass")
        kill(conn)
        # What the kill's teardown does: the target and its network are gone.
        docker.containers.clear()
        docker.networks.clear()
        record_test_result(conn, RUN, "tc-02", "pass")  # refused, since the run is killed

    monkeypatch.setattr(pipeline, "execute_test_cases", killed_while_executing)

    pipeline.run_pipeline(conn, plan, lifecycle)

    run = the_run(conn)
    assert (run.status, run.cleanup_status) == ("killed", "verified")
    # Only the first look: after the kill there was nothing left to look at.
    assert len(EnvironmentEventLog(RUN).read()) == 3
    stored = get_stored_attack_footprint(conn, RUN)
    assert stored.run_status == "killed"
    assert "run_did_not_complete_normally" in stored.missing_evidence


def test_a_target_that_stops_during_the_run_is_recorded_as_changed(conn, plan, docker, lifecycle, monkeypatch):
    def target_stops(conn, plan, environment, look=None):
        docker.containers[CONTAINER] = "exited"
        pass_every_test_case(conn, plan, environment)

    monkeypatch.setattr(pipeline, "execute_test_cases", target_stops)

    pipeline.run_pipeline(conn, plan, lifecycle)

    events = EnvironmentEventLog(RUN).read()
    states = [event for event in events if isinstance(event, ResourceObservationEvent)]
    assert [(e.baseline_state, e.observed_state, e.change_detected) for e in states] == [
        (None, "running", None),
        ("running", "stopped", True),
    ]
    # A stopped target isn't probed. With no attack logged, nothing is paired with the change.
    assert not [event for event in events[3:] if isinstance(event, TargetResponseEvent)]
    assert get_stored_attack_footprint(conn, RUN).footprint.correlations == []
    assert the_run(conn).cleanup_status == "verified"


# ---- Runs that get stuck (5.14.4): OCMER stops them as a kill does, and they end as error.

LIMIT_REASON = time_limit_reason(30)


def test_a_run_ocmer_stops_while_its_test_cases_execute_ends_as_error(conn, plan, docker, lifecycle, monkeypatch):
    def stopped_between_test_cases(conn, plan, environment, look=None):
        record_test_result(conn, RUN, "tc-01", "pass")
        assert stop_run(conn, RUN, LIMIT_REASON, lambda run_id: tear_down_run(run_id, lifecycle)) == "stopped"
        record_test_result(conn, RUN, "tc-02", "pass")  # refused, since the run has ended

    monkeypatch.setattr(pipeline, "execute_test_cases", stopped_between_test_cases)

    pipeline.run_pipeline(conn, plan, lifecycle)

    run = the_run(conn)
    assert (run.status, run.error_reason, run.killed_by) == ("error", LIMIT_REASON, None)
    assert [case.result for case in run.test_cases] == ["pass", "not_run"]
    assert (docker.containers, docker.networks) == ({}, set())
    assert run.cleanup_status == "verified"


def test_a_step_in_progress_ends_when_ocmer_stops_the_run_at_its_time_limit(
    saved_plan, empty_database_url, docker, lifecycle, monkeypatch
):
    monkeypatch.setattr(run_records, "KILL_CHECK_SECONDS", 0.01)
    ready = threading.Event()

    def execute(conn, plan, environment, look=None):
        record_test_result(conn, RUN, "tc-01", "pass")
        ready.set()
        # The next step runs in the target, as docker exec does, so it lasts until the target goes.
        wait_for(lambda: CONTAINER not in docker.containers, "the stop to remove the target")
        record_test_result(conn, RUN, "tc-02", "fail", actual_outcome="exit status 137")  # refused

    monkeypatch.setattr(pipeline, "execute_test_cases", execute)

    thread = pipeline.start_pipeline(saved_plan, lifecycle)
    assert ready.wait(WAIT)
    with psycopg.connect(empty_database_url, autocommit=True) as api:
        # The run has been going for longer than its time limit.
        api.execute(
            "UPDATE ocmer.scenario_executions SET created_at = now() - interval '31 minutes' WHERE run_key = %s",
            (RUN,),
        )
        stopped = stop_runs_past_their_time_limit(
            api, minutes=30, tear_down=lambda run_id: tear_down_run(run_id, lifecycle)
        )
    thread.join(WAIT)

    assert stopped == [RUN]
    assert not thread.is_alive()
    run = read_run(empty_database_url)
    assert (run.status, run.error_reason, run.killed_by) == ("error", LIMIT_REASON, None)
    assert [case.result for case in run.test_cases] == ["pass", "not_run"]
    assert run.cleanup_status == "verified"
    assert (docker.containers, docker.networks) == ({}, set())


def test_the_pipeline_holds_the_runs_lock_while_it_carries_the_run_out(
    conn, plan, docker, lifecycle, monkeypatch, database_url
):
    free = {}
    with psycopg.connect(database_url, autocommit=True) as api:
        def execute(conn, plan, environment, look=None):
            free["during"] = try_hold_run(api, RUN)

        monkeypatch.setattr(pipeline, "execute_test_cases", execute)

        pipeline.run_pipeline(conn, plan, lifecycle)

        free["after"] = try_hold_run(api, RUN)
        let_go_of_run(api, RUN)

    assert free == {"during": False, "after": True}


def test_the_runs_lock_is_let_go_when_the_run_fails(conn, plan, docker, lifecycle, monkeypatch, database_url):
    def fails(conn, plan, environment, look=None):
        raise RuntimeError("no route to the target")

    monkeypatch.setattr(pipeline, "execute_test_cases", fails)

    with pytest.raises(RuntimeError):
        pipeline.run_pipeline(conn, plan, lifecycle)

    with psycopg.connect(database_url, autocommit=True) as api:
        assert try_hold_run(api, RUN) is True

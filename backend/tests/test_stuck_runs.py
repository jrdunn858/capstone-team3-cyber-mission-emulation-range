"""Stopping runs that get stuck (5.14.4): past their time limit, or with nothing carrying them out.

OCMER stops such a run as a kill does, but the run ends as error with the reason. The pipeline's
side of it, a run stopped while its test cases execute, is in test_run_pipeline.py.

Needs a running PostgreSQL (see README). Skipped if it can't connect.
"""

import asyncio
import time

import psycopg
import pytest
from fastapi.testclient import TestClient

from ocmer.api import app as app_module
from ocmer.api.schemas.scenarios import Scenario
from ocmer.config import Settings
from ocmer.db.run_queries import get_run_detail
from ocmer.db.runs import (
    active_run_keys,
    build_test_plan,
    claim_kill,
    finish_run,
    finish_stop,
    hold_run,
    let_go_of_run,
    mark_run_started,
    overdue_run_keys,
    provision_environment,
    release_kill,
    try_hold_run,
)
from ocmer.db.scenarios import save_scenario
from ocmer.services import stuck_runs
from ocmer.services.kill_switch import Cleanup, TeardownUnavailable, tear_down_run
from ocmer.services.stuck_runs import (
    LEFT_BEHIND_REASON,
    stop_run,
    stop_runs_left_behind,
    stop_runs_past_their_time_limit,
    time_limit_reason,
)

LIMIT_REASON = "Stopped by OCMER: the run passed its time limit of 30 minutes."
LEFT_BEHIND = "Still present after teardown: container ocmer-run-stop-linux-target-1."


@pytest.fixture
def scenario_id(conn, example_data):
    """The example scenario, saved and approved. It has two test cases."""
    save_scenario(conn, Scenario.model_validate(example_data))
    return example_data["scenario_id"]


@pytest.fixture
def new_run(conn, scenario_id):
    """Create a pending run of the example scenario, or a running one, created minutes_old ago."""

    def create(run_key, *, running=False, minutes_old=0):
        build_test_plan(conn, scenario_id, run_key=run_key)
        if running:
            mark_run_started(conn, run_key)
        if minutes_old:
            conn.execute(
                "UPDATE ocmer.scenario_executions SET created_at = created_at - make_interval(mins => %s)"
                " WHERE run_key = %s",
                (minutes_old, run_key),
            )
        return run_key

    return create


@pytest.fixture
def other_conn(database_url):
    """A second connection to the test database, as another process has."""
    with psycopg.connect(database_url, autocommit=True) as other:
        yield other


class FakeTeardown:
    """Stands in for the kill switch's tear_down_run, and records the runs it was asked to remove."""

    def __init__(self, cleanup=Cleanup("verified"), error=None):
        self.cleanup, self.error, self.runs = cleanup, error, []

    def __call__(self, run_id):
        self.runs.append(run_id)
        if self.error is not None:
            raise self.error
        return self.cleanup


def eventually(condition, seconds=5):
    """Wait until condition() is true, for things another process does in its own time."""
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "the condition never became true"
        time.sleep(0.05)


# ---- Ending a stopped run (finish_stop).


def test_a_stop_ends_the_run_as_error_with_the_reason_and_its_cleanup(conn, new_run):
    run_key = new_run("run-stop", running=True)
    claim = claim_kill(conn, run_key, "OCMER", LIMIT_REASON)

    assert finish_stop(conn, run_key, claim, LIMIT_REASON, "failed", LEFT_BEHIND) is True

    run = get_run_detail(conn, run_key)
    assert (run.status, run.error_reason) == ("error", LIMIT_REASON)
    # Nobody killed it: the claim only held the run while its environment was removed.
    assert (run.killed_by, run.killed_at, run.kill_reason) == (None, None, None)
    assert run.ended_at is not None
    assert [case.result for case in run.test_cases] == ["not_run", "not_run"]
    assert (run.cleanup_status, run.cleanup_error) == ("failed", LEFT_BEHIND)


def test_a_stop_whose_claim_an_operator_took_over_only_records_the_cleanup(conn, new_run):
    run_key = new_run("run-stop", running=True)
    claim = claim_kill(conn, run_key, "OCMER", LIMIT_REASON)
    release_kill(conn, run_key, claim)
    claim_kill(conn, run_key, "operator", "Taking too long")

    assert finish_stop(conn, run_key, claim, LIMIT_REASON, "verified") is False

    run = get_run_detail(conn, run_key)
    assert (run.status, run.killed_by, run.error_reason) == ("running", "operator", None)
    assert run.cleanup_status == "verified"


def test_a_stop_needs_a_reason(conn, new_run):
    run_key = new_run("run-stop", running=True)
    claim = claim_kill(conn, run_key, "OCMER", LIMIT_REASON)

    with pytest.raises(ValueError, match="reason"):
        finish_stop(conn, run_key, claim, "  ", "verified")


# ---- Which runs are stuck.


def test_runs_past_the_time_limit_are_the_active_ones_created_before_it(conn, new_run):
    old_pending = new_run("run-old-pending", minutes_old=31)
    old_running = new_run("run-old-running", running=True, minutes_old=45)
    young = new_run("run-young", running=True, minutes_old=29)
    old_finished = new_run("run-old-finished", running=True, minutes_old=60)
    finish_run(conn, old_finished, "failed")
    mine = {old_pending, old_running, young, old_finished}

    # Oldest first.
    assert [key for key in overdue_run_keys(conn, 30 * 60) if key in mine] == [old_running, old_pending]
    assert [key for key in active_run_keys(conn) if key in mine] == [old_running, old_pending, young]


def test_a_runs_lock_says_whether_something_is_carrying_it_out(conn, other_conn):
    hold_run(other_conn, "run-held")  # the pipeline, in another process
    try:
        assert try_hold_run(conn, "run-held") is False
        assert try_hold_run(conn, "run-free") is True  # each run has a lock of its own
        let_go_of_run(conn, "run-free")
    finally:
        let_go_of_run(other_conn, "run-held")

    assert try_hold_run(conn, "run-held") is True
    let_go_of_run(conn, "run-held")


def test_a_runs_lock_is_let_go_when_the_connection_holding_it_closes(conn, database_url):
    with psycopg.connect(database_url, autocommit=True) as pipeline:
        hold_run(pipeline, "run-held")
        assert try_hold_run(conn, "run-held") is False
    # As when the process holding it stops.
    eventually(lambda: try_hold_run(conn, "run-held"))
    let_go_of_run(conn, "run-held")


# ---- Stopping one run.


def test_stopping_a_run_removes_its_environment_and_ends_it_as_error(conn, new_run):
    run_key = new_run("run-stop", running=True)
    tear_down = FakeTeardown()

    assert stop_run(conn, run_key, LIMIT_REASON, tear_down) == "stopped"

    assert tear_down.runs == [run_key]
    run = get_run_detail(conn, run_key)
    assert (run.status, run.error_reason, run.killed_by) == ("error", LIMIT_REASON, None)
    assert (run.cleanup_status, run.cleanup_error) == ("verified", None)


def test_what_the_teardown_leaves_behind_is_the_stopped_runs_cleanup_result(conn, new_run):
    run_key = new_run("run-stop")

    assert stop_run(conn, run_key, LIMIT_REASON, FakeTeardown(Cleanup("failed", LEFT_BEHIND))) == "stopped"

    run = get_run_detail(conn, run_key)
    assert (run.status, run.cleanup_status, run.cleanup_error) == ("error", "failed", LEFT_BEHIND)


def test_when_docker_cant_be_reached_the_run_is_left_as_it_was_for_next_time(conn, new_run):
    run_key = new_run("run-stop", running=True)
    unreachable = FakeTeardown(error=TeardownUnavailable("Cannot connect to the Docker daemon"))

    assert stop_run(conn, run_key, LIMIT_REASON, unreachable) == "unreachable"

    run = get_run_detail(conn, run_key)
    assert (run.status, run.killed_by, run.error_reason, run.cleanup_status) == ("running", None, None, None)


def test_an_unexpected_teardown_failure_lets_go_of_the_run_and_is_raised(conn, new_run):
    run_key = new_run("run-stop", running=True)

    with pytest.raises(RuntimeError, match="unexpected"):
        stop_run(conn, run_key, LIMIT_REASON, FakeTeardown(error=RuntimeError("unexpected")))

    run = get_run_detail(conn, run_key)
    assert (run.status, run.killed_by) == ("running", None)


def test_a_run_an_operator_is_killing_is_left_to_the_kill(conn, new_run):
    run_key = new_run("run-stop", running=True)
    claim_kill(conn, run_key, "operator", "Taking too long")
    tear_down = FakeTeardown()

    assert stop_run(conn, run_key, LIMIT_REASON, tear_down) == "being_killed"

    assert tear_down.runs == []
    run = get_run_detail(conn, run_key)
    assert (run.status, run.killed_by, run.kill_reason) == ("running", "operator", "Taking too long")


@pytest.mark.parametrize("status", ["passed", "error", "killed"])
def test_a_finished_run_isnt_stopped(conn, new_run, status):
    run_key = new_run("run-stop", running=True)
    killed = {"killed_by": "operator", "kill_reason": "Taking too long"} if status == "killed" else {}
    finish_run(conn, run_key, status, **killed)
    tear_down = FakeTeardown()

    assert stop_run(conn, run_key, LIMIT_REASON, tear_down) == "not_active"

    assert tear_down.runs == []
    assert get_run_detail(conn, run_key).status == status


def test_a_run_that_doesnt_exist_isnt_stopped(conn):
    assert stop_run(conn, "run-nowhere", LIMIT_REASON, FakeTeardown()) == "not_active"


def test_a_stopped_runs_environment_is_removed_with_the_kill_switch(conn, scenario_id, docker, lifecycle):
    plan = build_test_plan(conn, scenario_id, run_key="run-stop")
    provision_environment(conn, plan, lifecycle, start=True)  # what a handed-off run leaves running
    assert docker.containers == {"ocmer-run-stop-linux-target-1": "running"}

    assert stop_run(conn, "run-stop", LIMIT_REASON, lambda run_id: tear_down_run(run_id, lifecycle)) == "stopped"

    assert (docker.containers, docker.networks) == ({}, set())
    run = get_run_detail(conn, "run-stop")
    assert (run.status, run.cleanup_status) == ("error", "verified")


# ---- Runs past their time limit.


def test_runs_past_their_time_limit_are_stopped_and_the_others_left_alone(conn, new_run):
    pending = new_run("run-limit-pending", minutes_old=31)
    running = new_run("run-limit-running", running=True, minutes_old=90)
    young = new_run("run-limit-young", running=True, minutes_old=10)
    tear_down = FakeTeardown()

    stopped = stop_runs_past_their_time_limit(conn, minutes=30, tear_down=tear_down)

    assert stopped == [running, pending]
    assert tear_down.runs == [running, pending]
    for run_key in stopped:
        run = get_run_detail(conn, run_key)
        assert (run.status, run.error_reason, run.cleanup_status) == ("error", LIMIT_REASON, "verified")
    assert get_run_detail(conn, young).status == "running"


def test_the_time_limit_is_the_settings_unless_given(conn, new_run, monkeypatch):
    monkeypatch.setattr(stuck_runs.settings, "run_time_limit_minutes", 5)
    run_key = new_run("run-limit", minutes_old=6)

    assert stop_runs_past_their_time_limit(conn, tear_down=FakeTeardown()) == [run_key]

    reason = get_run_detail(conn, run_key).error_reason
    assert reason == "Stopped by OCMER: the run passed its time limit of 5 minutes."


def test_by_default_the_time_limit_is_30_minutes_checked_every_30_seconds():
    # As the API contract, the README and the Help page say.
    fields = Settings.model_fields
    assert (fields["run_time_limit_minutes"].default, fields["stuck_run_check_seconds"].default) == (30, 30)


@pytest.mark.parametrize(("minutes", "wording"), [(30, "30 minutes"), (1, "1 minute"), (0.5, "0.5 minutes")])
def test_the_reason_gives_the_time_limit(minutes, wording):
    assert time_limit_reason(minutes) == f"Stopped by OCMER: the run passed its time limit of {wording}."


def test_a_run_that_cant_be_stopped_doesnt_keep_the_others_from_being_stopped(conn, new_run):
    first = new_run("run-limit-first", minutes_old=40)
    second = new_run("run-limit-second", minutes_old=35)

    def tear_down(run_id):
        if run_id == first:
            raise RuntimeError("unexpected")
        return Cleanup("verified")

    assert stop_runs_past_their_time_limit(conn, minutes=30, tear_down=tear_down) == [second]
    assert get_run_detail(conn, first).status == "pending"


# ---- Runs nothing is carrying out any more, when the API starts.


def test_runs_nothing_is_carrying_out_are_stopped_and_the_others_left_alone(conn, new_run, other_conn):
    left = new_run("run-left-1", running=True)  # its pipeline stopped with the old server
    handed_off = new_run("run-left-2")  # run_scenario.py without --pipeline: nothing ever carries it out
    going = new_run("run-left-3", running=True)  # a command-line pipeline is still carrying it out
    hold_run(other_conn, going)
    tear_down = FakeTeardown()
    try:
        stopped = stop_runs_left_behind(conn, tear_down=tear_down)
    finally:
        let_go_of_run(other_conn, going)

    assert stopped == [left, handed_off]
    assert tear_down.runs == [left, handed_off]
    for run_key in stopped:
        run = get_run_detail(conn, run_key)
        assert (run.status, run.error_reason, run.cleanup_status) == ("error", LEFT_BEHIND_REASON, "verified")
    assert get_run_detail(conn, going).status == "running"
    # The locks taken while stopping them were let go again.
    assert try_hold_run(other_conn, left) is True
    let_go_of_run(other_conn, left)


# ---- The API (app startup).


async def idle_watch():
    """Stands in for watch_for_stuck_runs: waits until it's cancelled."""
    await asyncio.sleep(3600)


def test_when_the_api_starts_it_stops_runs_left_behind_and_then_watches_for_stuck_ones(monkeypatch):
    calls, cancelled = [], []

    async def watch():
        calls.append("watch")
        try:
            await asyncio.sleep(3600)
        except asyncio.CancelledError:
            cancelled.append(True)
            raise

    monkeypatch.setattr(app_module.settings, "migrate_on_startup", True)
    monkeypatch.setattr(app_module, "prepare_database", lambda url: (False, []))
    monkeypatch.setattr(stuck_runs, "on_own_connection", lambda check: calls.append(check) or ["run-left-1"])
    monkeypatch.setattr(stuck_runs, "watch_for_stuck_runs", watch)

    with TestClient(app_module.app) as client:
        assert client.get("/openapi.json").status_code == 200
        # Before the first request, and on a connection of its own.
        assert calls == [stuck_runs.stop_runs_left_behind, "watch"]
    # The watch ends with the server.
    assert cancelled == [True]


def test_a_failure_to_stop_runs_left_behind_doesnt_keep_the_api_from_starting(monkeypatch):
    def database_gone(check):
        raise psycopg.OperationalError("the database went away")

    monkeypatch.setattr(app_module.settings, "migrate_on_startup", True)
    monkeypatch.setattr(app_module, "prepare_database", lambda url: (False, []))
    monkeypatch.setattr(stuck_runs, "on_own_connection", database_gone)
    monkeypatch.setattr(stuck_runs, "watch_for_stuck_runs", idle_watch)

    with TestClient(app_module.app) as client:
        assert client.get("/openapi.json").status_code == 200


def test_without_the_database_at_startup_no_run_is_stopped(monkeypatch):
    # The autouse no_database_on_app_startup fixture turns migrate_on_startup off.
    calls = []
    monkeypatch.setattr(stuck_runs, "on_own_connection", lambda check: calls.append(check) or [])
    monkeypatch.setattr(stuck_runs, "watch_for_stuck_runs", lambda: calls.append("watch") or idle_watch())

    with TestClient(app_module.app) as client:
        assert client.get("/openapi.json").status_code == 200

    assert calls == []


def test_the_watch_checks_the_time_limit_again_after_a_check_fails(monkeypatch):
    checks = []

    def check(what):
        checks.append(what)
        if len(checks) == 1:
            raise psycopg.OperationalError("the database went away")
        return []

    monkeypatch.setattr(stuck_runs, "on_own_connection", check)

    async def watch_three_checks():
        watch = asyncio.create_task(stuck_runs.watch_for_stuck_runs(check_every=0))
        while len(checks) < 3:
            await asyncio.sleep(0.01)
        watch.cancel()
        with pytest.raises(asyncio.CancelledError):
            await watch

    asyncio.run(asyncio.wait_for(watch_three_checks(), timeout=10))

    assert checks[:3] == [stuck_runs.stop_runs_past_their_time_limit] * 3

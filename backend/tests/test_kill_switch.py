"""Killing a run's environment (5.4.1, 1.5, 1.5.4), with a fake lifecycle instead of Docker."""

import pytest

from ocmer.services import kill_switch
from ocmer.services.kill_switch import Cleanup, TeardownUnavailable, tear_down_run
from ocmer.services.range_lifecycle import RangeNotFoundError, RangeOperationError

DOCKER_DOWN = RangeOperationError("command failed: docker ps -a\nCannot connect to the Docker daemon")


class FakeLifecycle:
    """Answers kill and destroy the way the test sets up, and records the calls.

    kill can be a list of answers, one for each kill in turn; a single answer is given every time.
    """

    def __init__(self, kill=None, destroy=None):
        self.kill_answers = kill if isinstance(kill, list) else None
        self.kill_answer = kill
        self.destroy_answer = destroy
        self.calls = []

    def kill(self, range_id):
        self.calls.append(("kill", range_id))
        answer = self.kill_answers.pop(0) if self.kill_answers is not None else self.kill_answer
        if isinstance(answer, Exception):
            raise answer
        return answer

    def destroy(self, range_id):
        self.calls.append(("destroy", range_id))
        if isinstance(self.destroy_answer, Exception):
            raise self.destroy_answer
        return {"range_id": range_id, "status": "destroyed"}


def kill_report(containers=(), network=None):
    """A kill report with these resources left behind."""
    return {
        "range_id": "run-0001",
        "status": "killed",
        "removed_containers": [],
        "removed_network": None,
        "leftovers": {
            "status": "leftovers_found" if containers or network else "clean",
            "leftover_containers": list(containers),
            "leftover_network": network,
        },
        "message": "Run environment killed.",
    }


def test_the_runs_environment_is_killed():
    lifecycle = FakeLifecycle(kill=kill_report())

    assert tear_down_run("run-0001", lifecycle) == Cleanup("verified")
    assert lifecycle.calls == [("kill", "run-0001")]  # nothing left: no teardown to route through


def test_a_run_without_an_environment_has_nothing_to_remove():
    # kill never raises RangeNotFoundError: an environment that doesn't exist
    # is killed successfully with nothing to remove.
    lifecycle = FakeLifecycle(kill=kill_report())

    assert tear_down_run("run-0001", lifecycle) == Cleanup("verified")


def test_what_was_left_behind_is_routed_through_the_normal_teardown():
    lifecycle = FakeLifecycle(
        kill=kill_report(containers=["ocmer-run-0001-linux-target-1"], network="ocmer-run-0001-network")
    )

    assert tear_down_run("run-0001", lifecycle) == Cleanup("verified")
    assert lifecycle.calls == [("kill", "run-0001"), ("destroy", "run-0001")]


def test_residue_the_normal_teardown_cant_remove_is_listed():
    lifecycle = FakeLifecycle(
        kill=kill_report(containers=["ocmer-run-0001-linux-target-1"]),
        destroy=RangeOperationError("destruction of range 'run-0001' was incomplete."),
    )

    assert tear_down_run("run-0001", lifecycle) == Cleanup(
        "failed", "Still present after teardown: container ocmer-run-0001-linux-target-1."
    )


def test_residue_that_vanished_before_the_teardown_is_verified():
    # The second kill finds nothing left, which is what removes the registry entry the first kept.
    lifecycle = FakeLifecycle(
        kill=[kill_report(network="ocmer-run-0001-network"), kill_report()],
        destroy=RangeNotFoundError("no range with range_id 'run-0001' exists"),
    )

    assert tear_down_run("run-0001", lifecycle) == Cleanup("verified")
    assert lifecycle.calls == [("kill", "run-0001"), ("destroy", "run-0001"), ("kill", "run-0001")]


def test_only_what_remains_after_a_failed_teardown_is_named():
    # destroy removed the container before failing on the network, so only the network is left.
    lifecycle = FakeLifecycle(
        kill=[
            kill_report(containers=["ocmer-run-0001-linux-target-1"], network="ocmer-run-0001-network"),
            kill_report(network="ocmer-run-0001-network"),
        ],
        destroy=RangeOperationError("destruction of range 'run-0001' was incomplete."),
    )

    assert tear_down_run("run-0001", lifecycle) == Cleanup(
        "failed", "Still present after teardown: network ocmer-run-0001-network."
    )


def test_when_docker_cant_say_whats_left_after_a_failed_teardown_the_kills_report_is_named():
    lifecycle = FakeLifecycle(
        kill=[kill_report(containers=["ocmer-run-0001-linux-target-1"]), DOCKER_DOWN],
        destroy=RangeOperationError("destruction of range 'run-0001' was incomplete."),
    )

    assert tear_down_run("run-0001", lifecycle) == Cleanup(
        "failed", "Still present after teardown: container ocmer-run-0001-linux-target-1."
    )


def test_docker_being_unreachable_means_nothing_was_stopped():
    lifecycle = FakeLifecycle(kill=DOCKER_DOWN)

    with pytest.raises(TeardownUnavailable, match="command failed: docker ps -a$"):
        tear_down_run("run-0001", lifecycle)


def test_the_real_lifecycle_is_used_by_default_and_logged(monkeypatch):
    lifecycle = FakeLifecycle(kill=kill_report())
    logging_set_up = []
    monkeypatch.setattr(kill_switch, "DockerComposeRangeLifecycle", lambda: lifecycle)
    monkeypatch.setattr(kill_switch, "setup_lifecycle_logging", lambda: logging_set_up.append(True))

    assert tear_down_run("run-0001") == Cleanup("verified")
    assert lifecycle.calls == [("kill", "run-0001")]
    assert logging_set_up == [True]


def test_a_lifecycle_that_cant_start_means_nothing_was_stopped(monkeypatch):
    def missing_compose_file():
        raise RangeOperationError("Compose file not found: /repo/compose.yaml")

    monkeypatch.setattr(kill_switch, "DockerComposeRangeLifecycle", missing_compose_file)

    with pytest.raises(TeardownUnavailable, match="Compose file not found"):
        tear_down_run("run-0001")


# ---- A kill ends within its minute (5.14.3).


def test_a_removal_that_ran_out_of_time_isnt_tried_again():
    report = kill_report(containers=["ocmer-run-0001-linux-target-1"])
    report["removal_timed_out"] = True
    lifecycle = FakeLifecycle(kill=report)

    assert tear_down_run("run-0001", lifecycle) == Cleanup(
        "failed", "Still present after teardown: container ocmer-run-0001-linux-target-1."
    )
    assert lifecycle.calls == [("kill", "run-0001")]  # no destroy, and no second kill


def test_a_kill_ends_inside_its_minute_when_docker_stops_removing_things(docker, lifecycle):
    # On the real lifecycle: every removal waits out its time limit. Before, the leftovers went
    # through destroy and a second kill as well, 6 time limits in all, about a minute.
    docker.containers["ocmer-run-0001-linux-target-1"] = "running"
    docker.networks.add("ocmer-run-0001-network")
    docker.hang.update({"rm", "network rm"})

    cleanup = tear_down_run("run-0001", lifecycle)

    timed_out = [name for name, _ in docker.calls if name in docker.hang]
    assert timed_out == ["rm", "network rm"]  # 20 seconds of time limits
    assert cleanup == Cleanup(
        "failed",
        "Still present after teardown: container ocmer-run-0001-linux-target-1, network ocmer-run-0001-network.",
    )

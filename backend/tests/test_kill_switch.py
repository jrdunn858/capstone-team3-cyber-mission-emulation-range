"""Killing a run's environment (5.4.1, 1.5), with a fake lifecycle instead of Docker."""

import pytest

from ocmer.services import kill_switch
from ocmer.services.kill_switch import Cleanup, TeardownUnavailable, tear_down_run
from ocmer.services.range_lifecycle import RangeOperationError

DOCKER_DOWN = RangeOperationError("command failed: docker ps -a\nCannot connect to the Docker daemon")


class FakeLifecycle:
    """Answers kill the way the test sets up, and records the calls."""

    def __init__(self, kill=None):
        self.kill_answer = kill
        self.calls = []

    def kill(self, range_id):
        self.calls.append(("kill", range_id))
        if isinstance(self.kill_answer, Exception):
            raise self.kill_answer
        return self.kill_answer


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
    assert lifecycle.calls == [("kill", "run-0001")]


def test_a_run_without_an_environment_has_nothing_to_remove():
    # kill never raises RangeNotFoundError: an environment that doesn't exist
    # is killed successfully with nothing to remove.
    lifecycle = FakeLifecycle(kill=kill_report())

    assert tear_down_run("run-0001", lifecycle) == Cleanup("verified")


def test_what_was_left_behind_is_listed():
    lifecycle = FakeLifecycle(
        kill=kill_report(
            containers=["ocmer-run-0001-linux-target-1"], network="ocmer-run-0001-network"
        )
    )

    assert tear_down_run("run-0001", lifecycle) == Cleanup(
        "failed",
        "Still present after teardown: container ocmer-run-0001-linux-target-1, network ocmer-run-0001-network.",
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

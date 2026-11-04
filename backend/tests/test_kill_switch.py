"""Tearing down a killed run's environment (5.4.1), with a fake lifecycle instead of Docker."""

import pytest

from ocmer.services import kill_switch
from ocmer.services.kill_switch import Cleanup, TeardownUnavailable, tear_down_run
from ocmer.services.range_lifecycle import RangeNotFoundError, RangeOperationError


class FakeLifecycle:
    """Answers destroy and status the way the test sets up, and records the calls."""

    def __init__(self, destroy=None, status=None):
        self.destroy_error = destroy
        self.status_answer = status
        self.calls = []

    def destroy(self, range_id):
        self.calls.append(("destroy", range_id))
        if self.destroy_error:
            raise self.destroy_error
        return {"range_id": range_id, "status": "destroyed"}

    def status(self, range_id):
        self.calls.append(("status", range_id))
        if isinstance(self.status_answer, Exception):
            raise self.status_answer
        return self.status_answer


def report(containers=(), network_exists=False):
    """A lifecycle status report with these containers left."""
    return {
        "containers": [{"name": name, "status": "running"} for name in containers],
        "network": {"name": "ocmer-run-0001-network", "exists": network_exists},
    }


INCOMPLETE = RangeOperationError("destruction of range 'run-0001' was incomplete. ...")
DOCKER_DOWN = RangeOperationError("command failed: docker ps -a\nCannot connect to the Docker daemon")


def test_the_runs_environment_is_destroyed():
    lifecycle = FakeLifecycle()

    assert tear_down_run("run-0001", lifecycle) == Cleanup("verified")
    assert lifecycle.calls == [("destroy", "run-0001")]


def test_a_run_without_an_environment_has_nothing_to_remove():
    lifecycle = FakeLifecycle(destroy=RangeNotFoundError("no range with range_id 'run-0001' exists"))

    assert tear_down_run("run-0001", lifecycle) == Cleanup("verified")


def test_what_was_left_behind_is_listed():
    lifecycle = FakeLifecycle(
        destroy=INCOMPLETE, status=report(["ocmer-run-0001-linux-target-1"], network_exists=True)
    )

    assert tear_down_run("run-0001", lifecycle) == Cleanup(
        "failed",
        "Still present after teardown: container ocmer-run-0001-linux-target-1, network ocmer-run-0001-network.",
    )
    assert lifecycle.calls == [("destroy", "run-0001"), ("status", "run-0001")]


@pytest.mark.parametrize(
    "status", [RangeNotFoundError("no range"), report()], ids=["range gone", "nothing left"]
)
def test_a_failed_destroy_that_left_nothing_is_verified(status):
    lifecycle = FakeLifecycle(destroy=INCOMPLETE, status=status)

    assert tear_down_run("run-0001", lifecycle) == Cleanup("verified")


def test_docker_being_unreachable_means_nothing_was_stopped():
    lifecycle = FakeLifecycle(destroy=DOCKER_DOWN, status=DOCKER_DOWN)

    with pytest.raises(TeardownUnavailable, match="command failed: docker ps -a$"):
        tear_down_run("run-0001", lifecycle)


def test_the_real_lifecycle_is_used_by_default_and_logged(monkeypatch):
    lifecycle = FakeLifecycle()
    logging_set_up = []
    monkeypatch.setattr(kill_switch, "DockerComposeRangeLifecycle", lambda: lifecycle)
    monkeypatch.setattr(kill_switch, "setup_lifecycle_logging", lambda: logging_set_up.append(True))

    assert tear_down_run("run-0001") == Cleanup("verified")
    assert lifecycle.calls == [("destroy", "run-0001")]
    assert logging_set_up == [True]


def test_a_lifecycle_that_cant_start_means_nothing_was_stopped(monkeypatch):
    def missing_compose_file():
        raise RangeOperationError("Compose file not found: /repo/compose.yaml")

    monkeypatch.setattr(kill_switch, "DockerComposeRangeLifecycle", missing_compose_file)

    with pytest.raises(TeardownUnavailable, match="Compose file not found"):
        tear_down_run("run-0001")

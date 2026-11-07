"""Exit codes of start_range.py and reset_range.py --start after the network health check.

A script exits 0 only when the check passed or was skipped. It exits 1 when the containers can't
communicate, or when the check itself couldn't run, as the scripts' docstrings say. The lifecycle
is replaced with a stand-in, so these tests don't need Docker.
"""

import json
import sys
from pathlib import Path

import pytest

from ocmer.services.range_lifecycle import RangeOperationError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import reset_range, start_range  # noqa: E402


class FakeLifecycle:
    """Starts and resets nothing, and answers the network health check with ``health``."""

    health: dict | Exception = {}
    checked = False

    def start(self, range_id):
        return {"range_id": range_id, "status": "running"}

    def reset(self, range_id, start=False):
        return {"range_id": range_id, "status": "running" if start else "created"}

    def check_network_health(self, range_id):
        FakeLifecycle.checked = True
        if isinstance(FakeLifecycle.health, Exception):
            raise FakeLifecycle.health
        return FakeLifecycle.health


@pytest.fixture
def lifecycle(monkeypatch):
    FakeLifecycle.health = {}
    FakeLifecycle.checked = False
    for script in (start_range, reset_range):
        monkeypatch.setattr(script, "DockerComposeRangeLifecycle", FakeLifecycle)
        monkeypatch.setattr(script, "setup_lifecycle_logging", lambda: None)
    return FakeLifecycle


def run(monkeypatch, script, *args):
    monkeypatch.setattr(sys, "argv", ["script", "range-001", *args])
    return script.main()


def printed_report(capsys):
    """The JSON the script printed, without the "Verify with" lines after it."""
    return json.loads(capsys.readouterr().out.split("\nVerify with:")[0])


def health(status):
    return {"range_id": "range-001", "status": status, "pairs_tested": 1, "failed_pairs": [], "message": status}


@pytest.mark.parametrize(
    ("script", "args"),
    [(start_range, ()), (reset_range, ("--start",))],
    ids=["start_range", "reset_range --start"],
)
class TestExitCode:
    @pytest.mark.parametrize(("status", "expected"), [("passed", 0), ("skipped", 0), ("failed", 1)])
    def test_follows_the_check(self, lifecycle, monkeypatch, capsys, script, args, status, expected):
        lifecycle.health = health(status)

        assert run(monkeypatch, script, *args) == expected
        assert printed_report(capsys)["network_health"]["status"] == status

    def test_is_1_when_the_check_cannot_run(self, lifecycle, monkeypatch, capsys, script, args):
        lifecycle.health = RangeOperationError("Docker can't be reached")

        assert run(monkeypatch, script, *args) == 1
        assert printed_report(capsys)["network_health"] == {"status": "error", "message": "Docker can't be reached"}


def test_reset_range_create_does_not_check_the_network(lifecycle, monkeypatch, capsys):
    assert run(monkeypatch, reset_range, "--create") == 0
    assert lifecycle.checked is False
    assert "network_health" not in printed_report(capsys)

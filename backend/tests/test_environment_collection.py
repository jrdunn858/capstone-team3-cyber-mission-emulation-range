"""Epic 4.7.2: observations are real probe outputs and scoped to one run."""

from __future__ import annotations

import json
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from ocmer.services.environment_collection import RunEnvironmentCollector
from ocmer.services.environment_event_log import EnvironmentEventLog
from ocmer.services.environment_events import (
    RecoveryCheckEvent,
    ResourceObservationEvent,
    TargetIdentityEvent,
    TargetResponseEvent,
)

RUN = "run-20261129-example"
TARGET = f"ocmer-{RUN}-linux-target-1"
OTHER = "ocmer-run-20261129-other-linux-target-1"
T0 = datetime(2026, 11, 29, 12, tzinfo=timezone.utc)


class FakeLifecycle:
    def __init__(self):
        self.entries = [{"name": TARGET, "status": "running"}]
        self.range_id = RUN
        self.calls = []
        self.error = None

    def status(self, run_id):
        self.calls.append(run_id)
        if self.error:
            raise self.error
        return {"range_id": self.range_id, "containers": self.entries}


class FakeRunner:
    def __init__(self):
        self.calls = []
        self.identity = 'NAME="Ubuntu"\nID=ubuntu\nVERSION_ID="24.04"\n'
        self.command_results = []
        self.tcp_results = []

    def __call__(self, cmd, **kwargs):
        self.calls.append(list(cmd))
        assert cmd[:2] == ["docker", "exec"]
        assert kwargs["timeout"] <= 3
        if cmd[3] == "cat":
            return subprocess.CompletedProcess(cmd, 0, self.identity, "")
        results = self.tcp_results if cmd[3] == "bash" else self.command_results
        outcome = results.pop(0) if results else "responded"
        if outcome == "timed_out":
            raise subprocess.TimeoutExpired(cmd, 3)
        if outcome == "missing_docker":
            raise OSError("docker missing")
        if outcome == "refused":
            return subprocess.CompletedProcess(cmd, 1, "", "Connection refused")
        if outcome == "unreachable":
            return subprocess.CompletedProcess(cmd, 1, "", "unknown failure")
        return subprocess.CompletedProcess(cmd, 0, "", "")


class Clock:
    def __init__(self):
        self.current = T0
        self.elapsed = 0.0

    def now(self):
        value = self.current
        self.current += timedelta(seconds=1)
        return value

    def timer(self):
        self.elapsed += 0.01
        return self.elapsed


def make_collector(tmp_path, lifecycle=None, runner=None, clock=None):
    lifecycle = lifecycle if lifecycle is not None else FakeLifecycle()
    runner = runner if runner is not None else FakeRunner()
    clock = clock if clock is not None else Clock()
    log = EnvironmentEventLog(RUN, data_dir=tmp_path)
    collector = RunEnvironmentCollector(
        RUN, lifecycle, log=log, runner=runner, clock=clock.now, timer=clock.timer
    )
    return collector, lifecycle, runner, log


def test_472_collects_actual_target_identity_response_and_resource_status(tmp_path):
    collector, lifecycle, runner, log = make_collector(tmp_path)
    collector.start()
    events = log.read()
    assert len(events) == 3
    os_event = next(e for e in events if isinstance(e, TargetIdentityEvent))
    response = next(e for e in events if isinstance(e, TargetResponseEvent))
    resource = next(e for e in events if isinstance(e, ResourceObservationEvent))
    assert (os_event.observed_os_id, os_event.observed_os_version_id) == ("ubuntu", "24.04")
    assert response.outcome == "responded"
    assert response.response_time_ms is not None and response.response_time_ms > 0
    assert response.probe == f"docker-exec://{TARGET}/bin/true"
    assert resource.change_detected is None  # first observation has no previous baseline
    assert lifecycle.calls == [RUN]
    assert len(runner.calls) == 2
    assert all(e.run_id == RUN and e.target_id == TARGET for e in events)


def test_472_collection_stops_before_teardown(tmp_path):
    collector, lifecycle, _, log = make_collector(tmp_path)
    collector.start()
    collector.stop()
    assert len(log.read()) == 5  # baseline identity+response+state; final response+state
    assert all(e.run_id == RUN for e in log.read())
    with pytest.raises(RuntimeError, match="while its target environment exists"):
        collector.capture()


def test_472_unchanged_target_not_falsely_affected(tmp_path):
    collector, _, _, log = make_collector(tmp_path)
    collector.start()
    collector.stop()
    resource_events = [e for e in log.read() if isinstance(e, ResourceObservationEvent)]
    assert len(resource_events) == 2
    assert resource_events[0].change_detected is None
    assert resource_events[1].change_detected is False


def test_472_only_record_changes_in_the_actual_run(tmp_path):
    collector, lifecycle, _, log = make_collector(tmp_path)
    lifecycle.entries.append({"name": OTHER, "status": "running"})
    lifecycle.entries.append({"name": "some-unrelated-container", "status": "running"})
    collector.start()
    lifecycle.entries = [
        {"name": TARGET, "status": "stopped"},
        {"name": OTHER, "status": "stopped"},
    ]
    collector.stop()
    events = log.read()
    assert all(e.target_id == TARGET for e in events)
    changes = [e for e in events if isinstance(e, ResourceObservationEvent) and e.change_detected]
    assert len(changes) == 1 and changes[0].observed_state == "stopped"


def test_472_wrong_status_run_does_not_collect_another_runs_data(tmp_path):
    collector, lifecycle, runner, log = make_collector(tmp_path)
    lifecycle.range_id = "run-20261129-other"
    collector.start()
    assert log.read() == []
    assert runner.calls == []


def test_472_probe_failure_does_not_fabricate_response_latency(tmp_path):
    runner = FakeRunner()
    runner.command_results = ["timed_out"]
    collector, _, _, log = make_collector(tmp_path, runner=runner)
    collector.start()
    response = next(e for e in log.read() if isinstance(e, TargetResponseEvent))
    assert response.outcome == "timed_out"
    assert response.response_time_ms is None
    assert not any(isinstance(e, RecoveryCheckEvent) for e in log.read())


def test_472_recovery_only_after_observed_failure_then_success(tmp_path):
    runner = FakeRunner()
    runner.command_results = ["unreachable", "responded"]
    collector, _, _, log = make_collector(tmp_path, runner=runner)
    collector.start()
    collector.stop()
    recoveries = [e for e in log.read() if isinstance(e, RecoveryCheckEvent)]
    assert len(recoveries) == 1
    assert recoveries[0].recovered is True
    assert recoveries[0].recovery_time_ms > 0
    assert recoveries[0].resource_id == f"docker-exec://{TARGET}/bin/true"


def test_472_no_recovery_claim_without_subsequent_success(tmp_path):
    runner = FakeRunner()
    runner.command_results = ["unreachable", "timed_out"]
    collector, _, _, log = make_collector(tmp_path, runner=runner)
    collector.start()
    collector.stop()
    assert not any(isinstance(e, RecoveryCheckEvent) for e in log.read())


def test_472_tcp_refusal_is_actual_response_outcome_no_latency(tmp_path):
    runner = FakeRunner()
    runner.tcp_results = ["refused"]
    collector, _, _, log = make_collector(tmp_path, runner=runner)
    collector.start()
    collector.capture(test_case_id="tc-02", tcp_ports=[22])
    events = [e for e in log.read() if isinstance(e, TargetResponseEvent) and e.probe == "tcp://127.0.0.1:22"]
    assert len(events) == 1
    assert events[0].outcome == "connection_refused"
    assert events[0].response_time_ms is None
    assert events[0].test_case_id == "tc-02"
    assert runner.calls[-1] == ["docker", "exec", TARGET, "bash", "-c", "echo > /dev/tcp/127.0.0.1/22"]


@pytest.mark.parametrize("bad", [0, -1, 65536, "22", True, None])
def test_472_refuses_unvalidated_tcp_ports(tmp_path, bad):
    collector, _, runner, log = make_collector(tmp_path)
    collector.start()
    count = len(runner.calls)
    with pytest.raises(ValueError, match="ports"):
        collector.capture(tcp_ports=[bad])
    assert len(runner.calls) == count


def test_472_missing_target_identity_is_not_fabricated(tmp_path):
    runner = FakeRunner()
    runner.identity = "NAME=Ubuntu\n"  # no actual OS ID observation
    collector, _, _, log = make_collector(tmp_path, runner=runner)
    collector.start()
    assert not any(isinstance(e, TargetIdentityEvent) for e in log.read())
    assert any(isinstance(e, TargetResponseEvent) for e in log.read())


def test_472_missing_status_does_not_create_fake_events(tmp_path):
    collector, lifecycle, runner, log = make_collector(tmp_path)
    lifecycle.error = RuntimeError("Docker stopped responding")
    collector.start()
    collector.stop()
    assert log.read() == []
    assert runner.calls == []


def test_472_logging_failure_does_not_stop_collection(tmp_path):
    class BadLog:
        run_id = RUN
        def append(self, event):
            raise OSError("Disk full")
    collector, lifecycle, runner, _ = make_collector(tmp_path)
    collector.log = BadLog()
    collector.start()
    collector.stop()
    assert collector.logging_failures >= 4
    assert collector.events_recorded == 0
    assert len(runner.calls) >= 3


def test_472_invalid_run_id_never_reaches_filesystem(tmp_path):
    with pytest.raises(ValueError):
        EnvironmentEventLog("run-../../another-run", data_dir=tmp_path)
    with pytest.raises(ValueError):
        RunEnvironmentCollector("bad-run-id", FakeLifecycle())


def test_472_environment_log_is_separate_from_attacker_events(tmp_path):
    collector, _, _, log = make_collector(tmp_path)
    collector.start()
    assert log.path.name == "environment_events.jsonl"
    assert not (log.path.parent / "events.jsonl").exists()
    assert len(log.path.read_text(encoding="utf-8").splitlines()) == 3


def test_472_log_rejects_missing_or_wrong_run_id(tmp_path):
    log = EnvironmentEventLog(RUN, data_dir=tmp_path)
    with pytest.raises(ValueError):
        log.append({
            "event_type": "target_response", "timestamp": T0,
            "probe": "tcp://127.0.0.1:22", "outcome": "connection_refused",
        })
    with pytest.raises(ValueError, match="another run"):
        log.append({
            "event_type": "target_response", "run_id": "run-20261129-other",
            "timestamp": T0, "probe": "tcp://127.0.0.1:22",
            "outcome": "connection_refused",
        })
    assert not log.path.exists()


def test_472_log_reader_skips_corrupt_or_cross_run_records(tmp_path):
    collector, _, _, log = make_collector(tmp_path)
    collector.start()
    with log.path.open("ab") as fp:
        fp.write(b'not json\n')
        fp.write(b'{"event_type":"target_identity", "run_id":"run-20261129-other", "timestamp":"2026-11-29T12:00:00Z", "observed_os_id":"wrong"}\n')
        fp.write(b'{"incomplete":')  # missing newline means never completed
    assert len(log.read()) == 3
    assert all(e.run_id == RUN for e in log.read())


def test_472_recovery_is_distinguished_for_each_run(tmp_path):
    log_first = EnvironmentEventLog(RUN, data_dir=tmp_path)
    log_second = EnvironmentEventLog("run-20261129-second", data_dir=tmp_path)
    log_first.append({
        "event_type": "target_response", "run_id": RUN, "timestamp": T0,
        "probe": "tcp://127.0.0.1:22", "outcome": "connection_refused",
    })
    log_second.append({
        "event_type": "target_response", "run_id": "run-20261129-second", "timestamp": T0,
        "probe": "tcp://127.0.0.1:22", "outcome": "connection_refused",
    })
    assert log_first.path != log_second.path
    assert len(log_first.read()) == len(log_second.read()) == 1

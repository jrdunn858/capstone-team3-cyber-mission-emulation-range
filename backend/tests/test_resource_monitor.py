
import json
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from ocmer.services import resource_monitor
from ocmer.services.resource_monitor import (
    RunResourceMonitor,
    collect_resource_sample,
)


class FakeLifecycle:
    def __init__(self, names=("target-1", "target-2"), status="running", states=None):
        self.names = names
        self.current_status = status
        # Each container's state: by default all running when the range is, otherwise all stopped.
        self.states = states or {
            name: ("running" if status == "running" else "stopped")
            for name in names
        }

    def status(self, range_id):
        return {
            "status": self.current_status,
            "containers": [
                {"name": name, "status": self.states[name]}
                for name in self.names
            ],
        }


def fake_stats(command, **kwargs):
    names = command[5:]

    rows = [
        {
            "Name": name,
            "CPUPerc": "25%",
            "MemUsage": "100MiB / 2GiB",
        }
        for name in names
    ]

    return SimpleNamespace(
        stdout="\n".join(json.dumps(row) for row in rows)
    )


class TestResourceMonitor(unittest.TestCase):

    def test_cpu_and_memory_collection(self):
        sample = collect_resource_sample(
            "RUN-001",
            "range-001",
            FakeLifecycle(),
            fake_stats,
        )

        self.assertEqual(sample["run_id"], "RUN-001")
        self.assertEqual(sample["cpu_percent"], 50.0)
        self.assertAlmostEqual(sample["memory_mb"], 209.7152)

    def test_correct_run_association(self):
        first = RunResourceMonitor(
            "RUN-001",
            "range-001",
            FakeLifecycle(),
            runner=fake_stats,
        )

        second = RunResourceMonitor(
            "RUN-002",
            "range-002",
            FakeLifecycle(),
            runner=fake_stats,
        )

        first.sample_once()
        second.sample_once()

        self.assertEqual(first.samples[0]["run_id"], "RUN-001")
        self.assertEqual(second.samples[0]["run_id"], "RUN-002")
        self.assertEqual(len(first.samples), 1)

    def test_monitor_failure_does_not_stop_execution(self):
        def failing_stats(*args, **kwargs):
            raise OSError("Docker unavailable")

        monitor = RunResourceMonitor(
            "RUN-001",
            "range-001",
            FakeLifecycle(),
            runner=failing_stats,
        )

        monitor.start()

        try:
            # Simulate execution continuing independently.
            execution_result = sum([1, 2, 3])
            time.sleep(0.04)
        finally:
            monitor.stop()

        self.assertEqual(execution_result, 6)
        self.assertEqual(monitor.samples, [])
        self.assertIsNone(monitor.summary()["peak_cpu_percent"])
        self.assertIsNone(monitor.summary()["peak_memory_mb"])

    def test_missing_measurements_not_fabricated(self):
        def missing_stats(command, **kwargs):
            rows = [
                {
                    "Name": name,
                    "CPUPerc": "--",
                    "MemUsage": "--",
                }
                for name in command[5:]
            ]

            return SimpleNamespace(
                stdout="\n".join(json.dumps(row) for row in rows)
            )

        monitor = RunResourceMonitor(
            "RUN-001",
            "range-001",
            FakeLifecycle(),
            runner=missing_stats,
        )

        self.assertIsNone(monitor.sample_once())
        self.assertIsNone(monitor.summary()["peak_cpu_percent"])
        self.assertIsNone(monitor.summary()["peak_memory_mb"])

    def test_partial_measurements(self):
        def partial_stats(command, **kwargs):
            rows = [
                {
                    "Name": name,
                    "CPUPerc": "30%",
                    "MemUsage": "--",
                }
                for name in command[5:]
            ]

            return SimpleNamespace(
                stdout="\n".join(json.dumps(row) for row in rows)
            )

        monitor = RunResourceMonitor(
            "RUN-001",
            "range-001",
            FakeLifecycle(),
            runner=partial_stats,
        )

        sample = monitor.sample_once()

        self.assertEqual(sample["cpu_percent"], 60.0)
        self.assertIsNone(sample["memory_mb"])
        self.assertIsNone(monitor.summary()["peak_memory_mb"])

    def test_background_monitoring(self):
        monitor = RunResourceMonitor(
            "RUN-001",
            "range-001",
            FakeLifecycle(),
            interval_seconds=0.01,
            runner=fake_stats,
        )

        monitor.start()

        try:
            time.sleep(0.06)
        finally:
            monitor.stop()

        self.assertGreaterEqual(len(monitor.samples), 1)
        self.assertEqual(
            monitor.summary()["peak_cpu_percent"],
            50.0,
        )

    def test_inactive_environment(self):
        # Recorded rather than raised: the monitor turns any error into "no sample", so an
        # AssertionError raised here would let this test pass either way.
        asked = []

        def must_not_run(command, **kwargs):
            asked.append(command)
            return fake_stats(command, **kwargs)

        monitor = RunResourceMonitor(
            "RUN-001",
            "range-001",
            FakeLifecycle(status="stopped"),
            runner=must_not_run,
        )

        self.assertIsNone(monitor.sample_once())
        self.assertEqual(asked, [])
        self.assertIsNone(monitor.summary()["peak_cpu_percent"])

    def test_a_stopped_container_does_not_hide_the_others(self):
        # One target crashed, so the range is partial. The one still running is measured.
        lifecycle = FakeLifecycle(
            status="partial",
            states={"target-1": "running", "target-2": "stopped"},
        )
        asked = []

        def stats(command, **kwargs):
            asked.append(command[5:])
            return fake_stats(command, **kwargs)

        sample = collect_resource_sample("RUN-001", "range-001", lifecycle, stats)

        self.assertEqual(asked, [["target-1"]])
        self.assertEqual(sample["cpu_percent"], 25.0)
        self.assertAlmostEqual(sample["memory_mb"], 104.8576)

    def test_docker_is_looked_up_when_a_sample_is_taken(self):
        # So a stand-in for subprocess.run that is set after the module loads, such as the tests'
        # fake Docker, answers the monitor too.
        with mock.patch.object(resource_monitor.subprocess, "run", fake_stats):
            sample = RunResourceMonitor("RUN-001", "range-001", FakeLifecycle()).sample_once()

        self.assertEqual(sample["cpu_percent"], 50.0)

    def test_a_monitor_stopped_at_once_still_takes_its_first_sample(self):
        monitor = RunResourceMonitor(
            "RUN-001",
            "range-001",
            FakeLifecycle(),
            interval_seconds=60,
            runner=fake_stats,
        )

        # Stopped before its thread even begins: the soonest a short run could stop it.
        monitor.stop()
        monitor.start()
        self.assertTrue(monitor.stop(timeout=5))

        self.assertEqual(len(monitor.samples), 1)

    def test_stop_gives_up_on_a_stuck_sample_after_its_time_limit(self):
        release = threading.Event()

        def stuck_stats(command, **kwargs):
            release.wait(5)
            return fake_stats(command, **kwargs)

        monitor = RunResourceMonitor(
            "RUN-001",
            "range-001",
            FakeLifecycle(),
            runner=stuck_stats,
        )
        monitor.start()

        started = time.monotonic()
        stopped = monitor.stop(timeout=0.1)

        self.assertFalse(stopped)
        self.assertLess(time.monotonic() - started, 2)
        release.set()
        self.assertTrue(monitor.stop(timeout=5))

    def test_each_sample_is_handed_on_as_it_is_taken(self):
        handed = []
        monitor = RunResourceMonitor(
            "RUN-001",
            "range-001",
            FakeLifecycle(),
            runner=fake_stats,
            on_sample=handed.append,
        )

        sample = monitor.sample_once()

        self.assertEqual(handed, [sample])

    def test_a_failure_handling_a_sample_does_not_stop_the_measuring(self):
        def fails(sample):
            raise RuntimeError("database unavailable")

        monitor = RunResourceMonitor(
            "RUN-001",
            "range-001",
            FakeLifecycle(),
            runner=fake_stats,
            on_sample=fails,
        )

        with self.assertLogs("ocmer.evaluation", "WARNING"):
            first = monitor.sample_once()
        monitor.sample_once()

        self.assertEqual(first["cpu_percent"], 50.0)
        self.assertEqual(len(monitor.samples), 2)


if __name__ == "__main__":
    unittest.main()

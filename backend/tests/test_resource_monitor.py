
import json
import time
import unittest
from types import SimpleNamespace

from ocmer.services.resource_monitor import (
    RunResourceMonitor,
    collect_resource_sample,
)


class FakeLifecycle:
    def __init__(self, names=("target-1", "target-2"), status="running"):
        self.names = names
        self.current_status = status

    def status(self, range_id):
        return {
            "status": self.current_status,
            "containers": [
                {"name": name, "status": "running"}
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
        def must_not_run(*args, **kwargs):
            raise AssertionError("Docker stats should not run.")

        monitor = RunResourceMonitor(
            "RUN-001",
            "range-001",
            FakeLifecycle(status="stopped"),
            runner=must_not_run,
        )

        self.assertIsNone(monitor.sample_once())
        self.assertIsNone(monitor.summary()["peak_cpu_percent"])


if __name__ == "__main__":
    unittest.main()

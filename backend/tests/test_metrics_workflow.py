
"""Integration tests for Sprint 2 timing and resource metrics."""

import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

from ocmer.services.run_timing import record_run_start, record_run_finish
from ocmer.services.resource_monitor import RunResourceMonitor
from ocmer.services.run_metrics import RunMetricsStore


class FakeLifecycle:
    """Simulate a running Docker target environment."""

    def status(self, range_id):
        return {
            "status": "running",
            "containers": [
                {"name": "target-1", "status": "running"},
                {"name": "target-2", "status": "running"},
            ],
        }


def fake_docker_stats(command, **kwargs):
    """Return representative Docker CPU and memory measurements."""

    rows = [
        {
            "Name": name,
            "CPUPerc": "25%",
            "MemUsage": "100MiB / 2GiB",
        }
        for name in command[5:]
    ]

    return SimpleNamespace(
        stdout="\n".join(json.dumps(row) for row in rows)
    )


class TestMetricsWorkflow(unittest.TestCase):

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)

        self.db_path = Path(temp.name) / "metrics.sqlite3"

        self.runs = {
            run_id: {
                "status": "pending",
                "started_at": None,
                "ended_at": None,
                "duration_seconds": None,
            }
            for run_id in ("RUN-001", "RUN-002")
        }

        self.store = RunMetricsStore(
            self.db_path,
            self.runs.__contains__,
        )

        self.start_time = datetime(
            2026, 10, 20, 12, 0, tzinfo=timezone.utc
        )

    def create_monitor(self, run_id, runner=fake_docker_stats):
        return RunResourceMonitor(
            run_id,
            "range-" + run_id[-3:],
            FakeLifecycle(),
            runner=runner,
        )

    def save_run_metrics(self, run_id, monitor):
        run = self.runs[run_id]
        summary = monitor.summary()

        metrics = {
            "run_id": run_id,
            "started_at": run["started_at"],
            "ended_at": run["ended_at"],
            "duration_seconds": run["duration_seconds"],
            "peak_cpu_percent": summary["peak_cpu_percent"],
            "peak_memory_mb": summary["peak_memory_mb"],
        }

        self.store.save_metrics(run_id, metrics)

    def test_complete_metrics_workflow(self):
        # Start a test run.
        record_run_start("RUN-001", self.runs, self.start_time)

        # Collect CPU and memory usage during execution.
        monitor = self.create_monitor("RUN-001")
        sample = monitor.sample_once()

        self.assertIsNotNone(sample)
        self.assertEqual(sample["run_id"], "RUN-001")

        # Finish the run after 90 seconds.
        end_time = self.start_time + timedelta(seconds=90)

        record_run_finish(
            "RUN-001", self.runs, "passed", end_time
        )

        # Save and retrieve the combined metrics.
        self.save_run_metrics("RUN-001", monitor)

        reopened_store = RunMetricsStore(
            self.db_path,
            self.runs.__contains__,
        )

        result = reopened_store.get_metrics("RUN-001")

        self.assertEqual(result["started_at"], self.start_time)
        self.assertEqual(result["ended_at"], end_time)
        self.assertEqual(result["duration_seconds"], 90.0)
        self.assertEqual(result["peak_cpu_percent"], 50.0)
        self.assertAlmostEqual(result["peak_memory_mb"], 209.7152)

    def test_failed_run_still_has_metrics(self):
        record_run_start("RUN-001", self.runs, self.start_time)

        monitor = self.create_monitor("RUN-001")
        monitor.sample_once()

        record_run_finish(
            "RUN-001",
            self.runs,
            "failed",
            self.start_time + timedelta(seconds=45),
        )

        self.save_run_metrics("RUN-001", monitor)

        result = self.store.get_metrics("RUN-001")

        self.assertEqual(self.runs["RUN-001"]["status"], "failed")
        self.assertEqual(result["duration_seconds"], 45.0)
        self.assertEqual(result["peak_cpu_percent"], 50.0)

    def test_monitoring_failure_does_not_stop_run(self):
        def failing_stats(*args, **kwargs):
            raise OSError("Docker stats unavailable")

        record_run_start("RUN-001", self.runs, self.start_time)

        monitor = self.create_monitor("RUN-001", failing_stats)

        # Monitoring fails, but the test can still finish.
        self.assertIsNone(monitor.sample_once())

        record_run_finish(
            "RUN-001",
            self.runs,
            "passed",
            self.start_time + timedelta(seconds=60),
        )

        self.save_run_metrics("RUN-001", monitor)

        result = self.store.get_metrics("RUN-001")

        self.assertEqual(result["duration_seconds"], 60.0)
        self.assertIsNone(result["peak_cpu_percent"])
        self.assertIsNone(result["peak_memory_mb"])

    def test_incomplete_run_has_no_completion(self):
        record_run_start("RUN-001", self.runs, self.start_time)

        monitor = self.create_monitor("RUN-001")
        monitor.sample_once()

        # Save measurements without completing the run.
        self.save_run_metrics("RUN-001", monitor)

        result = self.store.get_metrics("RUN-001")

        self.assertIsNone(result["ended_at"])
        self.assertIsNone(result["duration_seconds"])
        self.assertEqual(self.runs["RUN-001"]["status"], "running")

    def test_reversed_timestamps_rejected(self):
        record_run_start("RUN-001", self.runs, self.start_time)

        monitor = self.create_monitor("RUN-001")
        monitor.sample_once()

        invalid_end = self.start_time - timedelta(seconds=30)

        with self.assertRaises(ValueError):
            record_run_finish(
                "RUN-001", self.runs, "passed", invalid_end
            )

        self.save_run_metrics("RUN-001", monitor)

        result = self.store.get_metrics("RUN-001")

        self.assertIsNone(result["ended_at"])
        self.assertIsNone(result["duration_seconds"])

    def test_runs_keep_separate_metrics(self):
        # First run.
        record_run_start("RUN-001", self.runs, self.start_time)

        first_monitor = self.create_monitor("RUN-001")
        first_monitor.sample_once()

        record_run_finish(
            "RUN-001",
            self.runs,
            "passed",
            self.start_time + timedelta(seconds=90),
        )

        self.save_run_metrics("RUN-001", first_monitor)

        # Second run has different measurements.
        def second_stats(command, **kwargs):
            rows = [
                {
                    "Name": name,
                    "CPUPerc": "10%",
                    "MemUsage": "50MiB / 2GiB",
                }
                for name in command[5:]
            ]

            return SimpleNamespace(
                stdout="\n".join(json.dumps(row) for row in rows)
            )

        record_run_start("RUN-002", self.runs, self.start_time)

        second_monitor = self.create_monitor("RUN-002", second_stats)
        second_monitor.sample_once()

        record_run_finish(
            "RUN-002",
            self.runs,
            "passed",
            self.start_time + timedelta(seconds=30),
        )

        self.save_run_metrics("RUN-002", second_monitor)

        first = self.store.get_metrics("RUN-001")
        second = self.store.get_metrics("RUN-002")

        self.assertEqual(first["duration_seconds"], 90.0)
        self.assertEqual(second["duration_seconds"], 30.0)
        self.assertEqual(first["peak_cpu_percent"], 50.0)
        self.assertEqual(second["peak_cpu_percent"], 20.0)

    def test_invalid_run_does_not_corrupt_metrics(self):
        record_run_start("RUN-001", self.runs, self.start_time)

        monitor = self.create_monitor("RUN-001")
        monitor.sample_once()

        record_run_finish(
            "RUN-001",
            self.runs,
            "passed",
            self.start_time + timedelta(seconds=60),
        )

        self.save_run_metrics("RUN-001", monitor)

        with self.assertRaises(ValueError):
            self.store.save_metrics(
                "RUN-999",
                {
                    "run_id": "RUN-999",
                    "duration_seconds": 60.0,
                },
            )

        result = self.store.get_metrics("RUN-001")

        self.assertEqual(result["duration_seconds"], 60.0)
        self.assertIsNone(self.store.get_metrics("RUN-999"))


if __name__ == "__main__":
    unittest.main()


import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ocmer.services.run_metrics import RunMetricsStore


class TestRunMetrics(unittest.TestCase):

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)

        self.db_path = Path(temp.name) / "test_metrics.sqlite3"

        self.known_runs = {"RUN-001", "RUN-002"}

        self.store = RunMetricsStore(
            self.db_path,
            self.known_runs.__contains__,
        )

        self.start = datetime(
            2026, 10, 18, 12, 0, tzinfo=timezone.utc
        )

        self.metrics = {
            "run_id": "RUN-001",
            "started_at": self.start,
            "ended_at": self.start + timedelta(seconds=90),
            "duration_seconds": 90.0,
            "peak_cpu_percent": 55.0,
            "peak_memory_mb": 128.0,
        }

    def test_save_and_retrieve_by_run_id(self):
        self.store.save_metrics("RUN-001", self.metrics)

        result = self.store.get_metrics("RUN-001")

        self.assertEqual(result["duration_seconds"], 90.0)
        self.assertEqual(result["peak_cpu_percent"], 55.0)
        self.assertEqual(result["peak_memory_mb"], 128.0)

    def test_metrics_remain_after_store_reopens(self):
        self.store.save_metrics("RUN-001", self.metrics)

        reopened = RunMetricsStore(
            self.db_path,
            self.known_runs.__contains__,
        )

        result = reopened.get_metrics("RUN-001")

        self.assertEqual(
            result["ended_at"],
            self.metrics["ended_at"],
        )

    def test_nonexistent_run_rejected(self):
        invalid = dict(self.metrics, run_id="RUN-404")

        with self.assertRaises(ValueError):
            self.store.save_metrics("RUN-404", invalid)

        self.assertIsNone(self.store.get_metrics("RUN-404"))

    def test_mismatched_run_rejected(self):
        with self.assertRaises(ValueError):
            self.store.save_metrics("RUN-002", self.metrics)

        self.assertIsNone(self.store.get_metrics("RUN-002"))

    def test_runs_do_not_share_metrics(self):
        self.store.save_metrics("RUN-001", self.metrics)

        other = dict(
            self.metrics,
            run_id="RUN-002",
            peak_cpu_percent=12.0,
        )

        self.store.save_metrics("RUN-002", other)

        self.assertEqual(
            self.store.get_metrics("RUN-001")["peak_cpu_percent"],
            55.0,
        )

        self.assertEqual(
            self.store.get_metrics("RUN-002")["peak_cpu_percent"],
            12.0,
        )

    def test_missing_measurements_stay_none(self):
        missing = dict(
            self.metrics,
            peak_cpu_percent=None,
            peak_memory_mb=None,
        )

        self.store.save_metrics("RUN-001", missing)

        result = self.store.get_metrics("RUN-001")

        self.assertIsNone(result["peak_cpu_percent"])
        self.assertIsNone(result["peak_memory_mb"])

    def test_running_run_has_no_fake_completion(self):
        running = dict(
            self.metrics,
            ended_at=None,
            duration_seconds=None,
        )

        self.store.save_metrics("RUN-001", running)

        result = self.store.get_metrics("RUN-001")

        self.assertIsNone(result["ended_at"])
        self.assertIsNone(result["duration_seconds"])

    def test_reversed_timestamps_rejected(self):
        invalid = dict(
            self.metrics,
            ended_at=self.start - timedelta(seconds=10),
            duration_seconds=10,
        )

        with self.assertRaises(ValueError):
            self.store.save_metrics("RUN-001", invalid)

        self.assertIsNone(self.store.get_metrics("RUN-001"))


if __name__ == "__main__":
    unittest.main()

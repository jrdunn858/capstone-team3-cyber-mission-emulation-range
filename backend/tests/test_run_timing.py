import unittest
from datetime import datetime, timedelta, timezone

from ocmer.services.run_timing import record_run_start, record_run_finish


class TestRunTiming(unittest.TestCase):

    def setUp(self):
        self.runs = {
            "RUN-001": {
                "status": "pending",
                "started_at": None,
                "ended_at": None,
                "duration_seconds": None,
            }
        }

        self.start_time = datetime(
            2026, 10, 18, 12, 0, tzinfo=timezone.utc
        )

    def test_start_timestamp(self):
        result = record_run_start(
            "RUN-001", self.runs, self.start_time
        )

        self.assertEqual(result["started_at"], self.start_time)
        self.assertEqual(result["status"], "running")

    def test_completion_timestamp(self):
        record_run_start("RUN-001", self.runs, self.start_time)

        end_time = self.start_time + timedelta(seconds=60)

        result = record_run_finish(
            "RUN-001", self.runs, "passed", end_time
        )

        self.assertEqual(result["ended_at"], end_time)
        self.assertEqual(result["status"], "passed")

    def test_duration_calculation(self):
        record_run_start("RUN-001", self.runs, self.start_time)

        end_time = self.start_time + timedelta(seconds=90)

        result = record_run_finish(
            "RUN-001", self.runs, "passed", end_time
        )

        self.assertEqual(result["duration_seconds"], 90.0)

    def test_incomplete_run_has_no_end_time(self):
        record_run_start("RUN-001", self.runs, self.start_time)

        self.assertIsNone(self.runs["RUN-001"]["ended_at"])
        self.assertIsNone(self.runs["RUN-001"]["duration_seconds"])

    def test_incomplete_status_rejected(self):
        record_run_start("RUN-001", self.runs, self.start_time)

        with self.assertRaises(ValueError):
            record_run_finish("RUN-001", self.runs, "running")

        self.assertIsNone(self.runs["RUN-001"]["ended_at"])

    def test_reversed_timestamps_rejected(self):
        record_run_start("RUN-001", self.runs, self.start_time)

        invalid_end = self.start_time - timedelta(seconds=30)

        with self.assertRaises(ValueError):
            record_run_finish(
                "RUN-001", self.runs, "passed", invalid_end
            )

        self.assertIsNone(self.runs["RUN-001"]["ended_at"])
        self.assertIsNone(self.runs["RUN-001"]["duration_seconds"])

    def test_pending_run_cannot_finish(self):
        with self.assertRaises(ValueError):
            record_run_finish("RUN-001", self.runs, "passed")

        self.assertIsNone(self.runs["RUN-001"]["ended_at"])

    def test_duplicate_finish_rejected(self):
        record_run_start("RUN-001", self.runs, self.start_time)

        end_time = self.start_time + timedelta(seconds=60)

        record_run_finish(
            "RUN-001", self.runs, "passed", end_time
        )

        with self.assertRaises(ValueError):
            record_run_finish(
                "RUN-001", self.runs, "passed", end_time
            )


if __name__ == "__main__":
    unittest.main()
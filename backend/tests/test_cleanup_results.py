
"""Unit tests for cleanup result recording."""

import unittest

from pydantic import ValidationError

from ocmer.services.cleanup_results import record_cleanup_result


class TestCleanupResults(unittest.TestCase):

    def setUp(self):
        self.runs = {
            "run-001": {
                "cleanup_status": None,
                "cleanup_error": None,
            },
            "run-002": {
                "cleanup_status": None,
                "cleanup_error": None,
            },
        }

    def report(self, status="verified", error=None, run_id="run-001"):
        return {
            "run_id": run_id,
            "cleanup_status": status,
            "cleanup_error": error,
        }

    def test_successful_cleanup(self):
        result = record_cleanup_result(
            "run-001",
            self.report(),
            self.runs,
        )

        self.assertEqual(result["cleanup_status"], "verified")
        self.assertIsNone(result["cleanup_error"])

    def test_failed_cleanup(self):
        result = record_cleanup_result(
            "run-001",
            self.report("failed", "Container still exists"),
            self.runs,
        )

        self.assertEqual(result["cleanup_status"], "failed")
        self.assertEqual(
            result["cleanup_error"],
            "Container still exists",
        )

    def test_malformed_report_does_not_overwrite_valid_result(self):
        record_cleanup_result(
            "run-001",
            self.report(),
            self.runs,
        )

        with self.assertRaises(ValidationError):
            record_cleanup_result(
                "run-001",
                self.report("unknown_status"),
                self.runs,
            )

        self.assertEqual(
            self.runs["run-001"]["cleanup_status"],
            "verified",
        )

    def test_missing_cleanup_status_rejected(self):
        report = self.report()
        del report["cleanup_status"]

        with self.assertRaises(ValidationError):
            record_cleanup_result("run-001", report, self.runs)

        self.assertIsNone(self.runs["run-001"]["cleanup_status"])

    def test_missing_cleanup_report_rejected(self):
        with self.assertRaises(ValidationError):
            record_cleanup_result("run-001", None, self.runs)

        self.assertIsNone(self.runs["run-001"]["cleanup_status"])

    def test_missing_cleanup_not_assumed_successful(self):
        self.assertIsNone(self.runs["run-001"]["cleanup_status"])
        self.assertIsNone(self.runs["run-001"]["cleanup_error"])

    def test_missing_run_id_rejected(self):
        report = self.report()
        del report["run_id"]

        with self.assertRaises(ValidationError):
            record_cleanup_result("run-001", report, self.runs)

    def test_nonexistent_run_rejected(self):
        with self.assertRaises(ValueError):
            record_cleanup_result(
                "run-999",
                self.report(run_id="run-999"),
                self.runs,
            )

    def test_wrong_run_association_rejected(self):
        with self.assertRaises(ValueError):
            record_cleanup_result(
                "run-002",
                self.report(run_id="run-001"),
                self.runs,
            )

        self.assertIsNone(self.runs["run-002"]["cleanup_status"])

    def test_failed_cleanup_requires_error(self):
        with self.assertRaises(ValidationError):
            record_cleanup_result(
                "run-001",
                self.report("failed"),
                self.runs,
            )

        self.assertIsNone(self.runs["run-001"]["cleanup_status"])

    def test_verified_cleanup_cannot_have_error(self):
        with self.assertRaises(ValidationError):
            record_cleanup_result(
                "run-001",
                self.report("verified", "Network still exists"),
                self.runs,
            )

        self.assertIsNone(self.runs["run-001"]["cleanup_status"])

    def test_runs_have_separate_cleanup_results(self):
        record_cleanup_result(
            "run-001",
            self.report(),
            self.runs,
        )

        record_cleanup_result(
            "run-002",
            self.report(
                "failed",
                "Network was not removed",
                "run-002",
            ),
            self.runs,
        )

        self.assertEqual(
            self.runs["run-001"]["cleanup_status"],
            "verified",
        )

        self.assertEqual(
            self.runs["run-002"]["cleanup_status"],
            "failed",
        )


if __name__ == "__main__":
    unittest.main()

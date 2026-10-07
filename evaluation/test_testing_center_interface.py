import unittest

from evaluation.testing_center_interface import handle_test_complete


class TestTestingCenterInterface(unittest.TestCase):

    def setUp(self):
        self.test_runs = {
            "RUN-001": ["TC-001", "TC-002"],
            "RUN-002": ["TC-003"],
        }

        self.evaluation_records = []
        self.event_log = []

    def test_test_complete_notification_creates_result(self):
        notification = {
            "testRunId": "RUN-001",
            "testCaseId": "TC-001",
            "expectedOutcome": "success",
            "observedOutcome": "success",
            "executionStatus": "completed",
        }

        result = handle_test_complete(
            notification,
            self.test_runs,
            self.evaluation_records,
            self.event_log,
        )

        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["testRunId"], "RUN-001")
        self.assertEqual(result["testCaseId"], "TC-001")
        self.assertEqual(len(self.evaluation_records), 1)

    def test_invalid_payload_is_rejected(self):
        notification = {
            "testRunId": "RUN-001",
            "testCaseId": "TC-001",
            "observedOutcome": "success",
            "executionStatus": "completed",
        }

        with self.assertRaises(ValueError):
            handle_test_complete(
                notification,
                self.test_runs,
                self.evaluation_records,
                self.event_log,
            )

        self.assertEqual(len(self.evaluation_records), 0)

    def test_duplicate_notification_is_idempotent(self):
        notification = {
            "testRunId": "RUN-001",
            "testCaseId": "TC-001",
            "expectedOutcome": "success",
            "observedOutcome": "success",
            "executionStatus": "completed",
        }

        first_result = handle_test_complete(
            notification,
            self.test_runs,
            self.evaluation_records,
            self.event_log,
        )

        second_result = handle_test_complete(
            notification,
            self.test_runs,
            self.evaluation_records,
            self.event_log,
        )

        self.assertEqual(first_result, second_result)

        # The duplicate should not create another record.
        self.assertEqual(len(self.evaluation_records), 1)

    def test_wrong_run_association_is_rejected(self):
        notification = {
            "testRunId": "RUN-002",
            "testCaseId": "TC-001",
            "expectedOutcome": "success",
            "observedOutcome": "success",
            "executionStatus": "completed",
        }

        with self.assertRaises(ValueError):
            handle_test_complete(
                notification,
                self.test_runs,
                self.evaluation_records,
                self.event_log,
            )

        self.assertEqual(len(self.evaluation_records), 0)

    def test_processing_event_is_logged(self):
        notification = {
            "testRunId": "RUN-001",
            "testCaseId": "TC-001",
            "expectedOutcome": "success",
            "observedOutcome": "success",
            "executionStatus": "completed",
        }

        handle_test_complete(
            notification,
            self.test_runs,
            self.evaluation_records,
            self.event_log,
        )

        self.assertEqual(len(self.event_log), 1)
        self.assertEqual(
            self.event_log[0]["event"],
            "test_complete_processed",
        )
        self.assertEqual(
            self.event_log[0]["testRunId"],
            "RUN-001",
        )
        self.assertEqual(
            self.event_log[0]["testCaseId"],
            "TC-001",
        )

    def test_rejected_notification_is_logged(self):
        notification = {
            "testRunId": "RUN-999",
            "testCaseId": "TC-001",
            "expectedOutcome": "success",
            "observedOutcome": "success",
            "executionStatus": "completed",
        }

        with self.assertRaises(ValueError):
            handle_test_complete(
                notification,
                self.test_runs,
                self.evaluation_records,
                self.event_log,
            )

        self.assertEqual(len(self.event_log), 1)
        self.assertEqual(
            self.event_log[0]["event"],
            "test_complete_rejected",
        )

    def test_duplicate_notification_is_logged(self):
        notification = {
            "testRunId": "RUN-001",
            "testCaseId": "TC-001",
            "expectedOutcome": "success",
            "observedOutcome": "success",
            "executionStatus": "completed",
        }

        handle_test_complete(
            notification,
            self.test_runs,
            self.evaluation_records,
            self.event_log,
        )

        handle_test_complete(
            notification,
            self.test_runs,
            self.evaluation_records,
            self.event_log,
        )

        self.assertEqual(
            self.event_log[-1]["event"],
            "duplicate_notification_ignored",
        )


if __name__ == "__main__":
    unittest.main()
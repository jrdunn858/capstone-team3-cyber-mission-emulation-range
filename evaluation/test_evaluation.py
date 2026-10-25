import unittest

from evaluation.evaluation import evaluate_test_case


class TestEvaluation(unittest.TestCase):

    def setUp(self):
        # Temporary test data representing runs and their test cases.
        self.test_runs = {
            "RUN-001": ["TC-001", "TC-002", "TC-003"],
            "RUN-002": ["TC-004", "TC-005"],
        }

    def test_pass_result(self):
        execution_result = {
            "testRunId": "RUN-001",
            "testCaseId": "TC-001",
            "expectedOutcome": "success",
            "observedOutcome": "success",
            "executionStatus": "completed",
        }

        result = evaluate_test_case(execution_result, self.test_runs)

        self.assertEqual(result["testRunId"], "RUN-001")
        self.assertEqual(result["testCaseId"], "TC-001")
        self.assertEqual(result["status"], "PASS")

    def test_fail_result(self):
        execution_result = {
            "testRunId": "RUN-001",
            "testCaseId": "TC-002",
            "expectedOutcome": "success",
            "observedOutcome": "failure",
            "executionStatus": "completed",
        }

        result = evaluate_test_case(execution_result, self.test_runs)

        self.assertEqual(result["testRunId"], "RUN-001")
        self.assertEqual(result["testCaseId"], "TC-002")
        self.assertEqual(result["status"], "FAIL")

    def test_interrupted_result(self):
        execution_result = {
            "testRunId": "RUN-001",
            "testCaseId": "TC-003",
            "expectedOutcome": "success",
            "observedOutcome": "unknown",
            "executionStatus": "interrupted",
        }

        result = evaluate_test_case(execution_result, self.test_runs)

        self.assertEqual(result["testRunId"], "RUN-001")
        self.assertEqual(result["testCaseId"], "TC-003")
        self.assertEqual(result["status"], "INTERRUPTED")

    def test_multiple_results_same_run(self):
        first_execution = {
            "testRunId": "RUN-001",
            "testCaseId": "TC-001",
            "expectedOutcome": "success",
            "observedOutcome": "success",
            "executionStatus": "completed",
        }

        second_execution = {
            "testRunId": "RUN-001",
            "testCaseId": "TC-002",
            "expectedOutcome": "success",
            "observedOutcome": "failure",
            "executionStatus": "completed",
        }

        first_result = evaluate_test_case(
            first_execution,
            self.test_runs,
        )

        second_result = evaluate_test_case(
            second_execution,
            self.test_runs,
        )

        self.assertEqual(first_result["testRunId"], "RUN-001")
        self.assertEqual(second_result["testRunId"], "RUN-001")

        self.assertEqual(first_result["testCaseId"], "TC-001")
        self.assertEqual(second_result["testCaseId"], "TC-002")

        self.assertNotEqual(
            first_result["testCaseId"],
            second_result["testCaseId"],
        )

    def test_nonexistent_run_rejected(self):
        execution_result = {
            "testRunId": "RUN-999",
            "testCaseId": "TC-001",
            "expectedOutcome": "success",
            "observedOutcome": "success",
            "executionStatus": "completed",
        }

        with self.assertRaises(ValueError):
            evaluate_test_case(
                execution_result,
                self.test_runs,
            )

    def test_nonexistent_test_case_rejected(self):
        execution_result = {
            "testRunId": "RUN-001",
            "testCaseId": "TC-999",
            "expectedOutcome": "success",
            "observedOutcome": "success",
            "executionStatus": "completed",
        }

        with self.assertRaises(ValueError):
            evaluate_test_case(
                execution_result,
                self.test_runs,
            )

    def test_wrong_run_association_rejected(self):
        # TC-001 exists, but belongs to RUN-001 rather than RUN-002.
        execution_result = {
            "testRunId": "RUN-002",
            "testCaseId": "TC-001",
            "expectedOutcome": "success",
            "observedOutcome": "success",
            "executionStatus": "completed",
        }

        with self.assertRaises(ValueError):
            evaluate_test_case(
                execution_result,
                self.test_runs,
            )


if __name__ == "__main__":
    unittest.main()
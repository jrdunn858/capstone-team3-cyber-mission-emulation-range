import unittest

from evaluation.evaluation import evaluate_test_case
from evaluation.run_evaluation import evaluate_run


class TestEvaluationWorkflow(unittest.TestCase):

    def setUp(self):
        self.test_runs = {
            "RUN-SUCCESS": ["TC-001", "TC-002"],
            "RUN-FAILED": ["TC-003", "TC-004"],
            "RUN-MIXED": ["TC-005", "TC-006"],
            "RUN-INTERRUPTED": ["TC-007", "TC-008"],
        }

        self.run_results = {}
        self.evaluation_records = []

    def process_result(self, execution_result):
        """
        Simulates an execution result being sent from the Testing Center
        to the Evaluation Framework.
        """

        result = evaluate_test_case(
            execution_result,
            self.test_runs,
        )

        # Only store the record after evaluation succeeds.
        self.evaluation_records.append(result)

        return result

    def test_successful_run(self):
        first = {
            "testRunId": "RUN-SUCCESS",
            "testCaseId": "TC-001",
            "expectedOutcome": "success",
            "observedOutcome": "success",
            "executionStatus": "completed",
        }

        second = {
            "testRunId": "RUN-SUCCESS",
            "testCaseId": "TC-002",
            "expectedOutcome": "success",
            "observedOutcome": "success",
            "executionStatus": "completed",
        }

        self.process_result(first)
        self.process_result(second)

        run_result = evaluate_run(
            "RUN-SUCCESS",
            self.test_runs["RUN-SUCCESS"],
            self.evaluation_records,
            self.run_results,
        )

        self.assertEqual(run_result["status"], "passed")

    def test_failed_run(self):
        first = {
            "testRunId": "RUN-FAILED",
            "testCaseId": "TC-003",
            "expectedOutcome": "success",
            "observedOutcome": "failure",
            "executionStatus": "completed",
        }

        second = {
            "testRunId": "RUN-FAILED",
            "testCaseId": "TC-004",
            "expectedOutcome": "success",
            "observedOutcome": "failure",
            "executionStatus": "completed",
        }

        self.process_result(first)
        self.process_result(second)

        run_result = evaluate_run(
            "RUN-FAILED",
            self.test_runs["RUN-FAILED"],
            self.evaluation_records,
            self.run_results,
        )

        self.assertEqual(run_result["status"], "failed")

    def test_mixed_result_run(self):
        first = {
            "testRunId": "RUN-MIXED",
            "testCaseId": "TC-005",
            "expectedOutcome": "success",
            "observedOutcome": "success",
            "executionStatus": "completed",
        }

        second = {
            "testRunId": "RUN-MIXED",
            "testCaseId": "TC-006",
            "expectedOutcome": "success",
            "observedOutcome": "failure",
            "executionStatus": "completed",
        }

        first_result = self.process_result(first)
        second_result = self.process_result(second)

        run_result = evaluate_run(
            "RUN-MIXED",
            self.test_runs["RUN-MIXED"],
            self.evaluation_records,
            self.run_results,
        )

        self.assertEqual(first_result["status"], "PASS")
        self.assertEqual(second_result["status"], "FAIL")
        self.assertEqual(run_result["status"], "failed")

    def test_interrupted_run(self):
        first = {
            "testRunId": "RUN-INTERRUPTED",
            "testCaseId": "TC-007",
            "expectedOutcome": "success",
            "observedOutcome": "success",
            "executionStatus": "completed",
        }

        second = {
            "testRunId": "RUN-INTERRUPTED",
            "testCaseId": "TC-008",
            "expectedOutcome": "success",
            "observedOutcome": "unknown",
            "executionStatus": "interrupted",
        }

        self.process_result(first)
        interrupted_result = self.process_result(second)

        run_result = evaluate_run(
            "RUN-INTERRUPTED",
            self.test_runs["RUN-INTERRUPTED"],
            self.evaluation_records,
            self.run_results,
        )

        self.assertEqual(interrupted_result["status"], "INTERRUPTED")
        self.assertEqual(run_result["status"], "failed")

    def test_results_remain_associated_with_correct_run_and_test_case(self):
        execution_result = {
            "testRunId": "RUN-SUCCESS",
            "testCaseId": "TC-001",
            "expectedOutcome": "success",
            "observedOutcome": "success",
            "executionStatus": "completed",
        }

        result = self.process_result(execution_result)

        self.assertEqual(result["testRunId"], "RUN-SUCCESS")
        self.assertEqual(result["testCaseId"], "TC-001")

    def test_malformed_result_does_not_corrupt_existing_records(self):
        valid_result = {
            "testRunId": "RUN-SUCCESS",
            "testCaseId": "TC-001",
            "expectedOutcome": "success",
            "observedOutcome": "success",
            "executionStatus": "completed",
        }

        self.process_result(valid_result)

        records_before = list(self.evaluation_records)

        malformed_result = {
            "testRunId": "RUN-SUCCESS",
            "testCaseId": "TC-002",
            # expectedOutcome is intentionally missing
            "observedOutcome": "success",
            "executionStatus": "completed",
        }

        with self.assertRaises(KeyError):
            self.process_result(malformed_result)

        self.assertEqual(
            self.evaluation_records,
            records_before,
        )

    def test_wrong_run_association_does_not_corrupt_records(self):
        valid_result = {
            "testRunId": "RUN-SUCCESS",
            "testCaseId": "TC-001",
            "expectedOutcome": "success",
            "observedOutcome": "success",
            "executionStatus": "completed",
        }

        self.process_result(valid_result)

        records_before = list(self.evaluation_records)

        invalid_result = {
            "testRunId": "RUN-MIXED",
            "testCaseId": "TC-001",
            "expectedOutcome": "success",
            "observedOutcome": "success",
            "executionStatus": "completed",
        }

        with self.assertRaises(ValueError):
            self.process_result(invalid_result)

        self.assertEqual(
            self.evaluation_records,
            records_before,
        )


if __name__ == "__main__":
    unittest.main()
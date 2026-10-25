import unittest

from evaluation.run_evaluation import evaluate_run, get_run_result


class TestRunEvaluation(unittest.TestCase):

    def setUp(self):
        self.run_results = {}

    def test_all_required_tests_pass(self):
        required_test_cases = ["TC-001", "TC-002"]

        test_results = [
            {
                "testRunId": "RUN-001",
                "testCaseId": "TC-001",
                "status": "PASS",
            },
            {
                "testRunId": "RUN-001",
                "testCaseId": "TC-002",
                "status": "PASS",
            },
        ]

        result = evaluate_run(
            "RUN-001",
            required_test_cases,
            test_results,
            self.run_results,
        )

        self.assertEqual(result["status"], "passed")

    def test_failed_test_fails_run(self):
        required_test_cases = ["TC-001", "TC-002"]

        test_results = [
            {
                "testRunId": "RUN-001",
                "testCaseId": "TC-001",
                "status": "PASS",
            },
            {
                "testRunId": "RUN-001",
                "testCaseId": "TC-002",
                "status": "FAIL",
            },
        ]

        result = evaluate_run(
            "RUN-001",
            required_test_cases,
            test_results,
            self.run_results,
        )

        self.assertEqual(result["status"], "failed")

    def test_missing_result_cannot_pass(self):
        required_test_cases = ["TC-001", "TC-002"]

        test_results = [
            {
                "testRunId": "RUN-001",
                "testCaseId": "TC-001",
                "status": "PASS",
            }
        ]

        result = evaluate_run(
            "RUN-001",
            required_test_cases,
            test_results,
            self.run_results,
        )

        self.assertEqual(result["status"], "failed")

    def test_incomplete_test_cannot_pass(self):
        required_test_cases = ["TC-001", "TC-002"]

        test_results = [
            {
                "testRunId": "RUN-001",
                "testCaseId": "TC-001",
                "status": "PASS",
            },
            {
                "testRunId": "RUN-001",
                "testCaseId": "TC-002",
                "status": "INTERRUPTED",
            },
        ]

        result = evaluate_run(
            "RUN-001",
            required_test_cases,
            test_results,
            self.run_results,
        )

        self.assertEqual(result["status"], "failed")

    def test_run_result_is_stored_and_retrievable(self):
        required_test_cases = ["TC-001"]

        test_results = [
            {
                "testRunId": "RUN-001",
                "testCaseId": "TC-001",
                "status": "PASS",
            }
        ]

        evaluate_run(
            "RUN-001",
            required_test_cases,
            test_results,
            self.run_results,
        )

        stored_result = get_run_result(
            "RUN-001",
            self.run_results,
        )

        self.assertEqual(stored_result["runId"], "RUN-001")
        self.assertEqual(stored_result["status"], "passed")

    def test_empty_run_cannot_pass(self):
        required_test_cases = []
        test_results = []

        result = evaluate_run(
            "RUN-001",
            required_test_cases,
            test_results,
            self.run_results,
        )

        self.assertEqual(result["status"], "failed")


if __name__ == "__main__":
    unittest.main()
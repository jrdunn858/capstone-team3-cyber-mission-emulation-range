from datetime import datetime, timezone


def evaluate_test_case(execution_result, test_runs):
    """
    Evaluate a test case execution and create an evaluation result.
    The result is associated with the correct test case and test run.
    """

    test_run_id = execution_result["testRunId"]
    test_case_id = execution_result["testCaseId"]

    # Reject results for a run that does not exist.
    if test_run_id not in test_runs:
        raise ValueError("Test run does not exist.")

    # Reject results if the test case does not belong to the specified run.
    if test_case_id not in test_runs[test_run_id]:
        raise ValueError("Test case does not exist in the specified run.")

    # Determine the evaluation result.
    if execution_result["executionStatus"] != "completed":
        status = "INTERRUPTED"
        reason = "Test execution did not complete."

    elif execution_result["observedOutcome"] == execution_result["expectedOutcome"]:
        status = "PASS"
        reason = "Expected outcome was observed."

    else:
        status = "FAIL"
        reason = "Expected outcome was not observed."

    return {
        "testRunId": test_run_id,
        "testCaseId": test_case_id,
        "status": status,
        "reason": reason,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
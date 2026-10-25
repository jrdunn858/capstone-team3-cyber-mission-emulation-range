def evaluate_run(run_id, required_test_cases, test_results, run_results):
    """
    Determine the overall result of a run from its individual
    test case results and store the result for later retrieval.
    """

    # Collect results belonging to this run.
    results_for_run = [
        result
        for result in test_results
        if result["testRunId"] == run_id
    ]

    # Match results to the required test cases.
    results_by_test_case = {
        result["testCaseId"]: result
        for result in results_for_run
    }

    # A run cannot pass if a required test result is missing.
    for test_case_id in required_test_cases:
        if test_case_id not in results_by_test_case:
            overall_result = "failed"
            break

        test_result = results_by_test_case[test_case_id]

        # Only a completed PASS result counts toward a successful run.
        if test_result["status"] != "PASS":
            overall_result = "failed"
            break
    else:
        # Prevent an empty run from being considered successful.
        if not required_test_cases:
            overall_result = "failed"
        else:
            overall_result = "passed"

    run_result = {
        "runId": run_id,
        "status": overall_result,
    }

    # Store the result so it can be retrieved later.
    run_results[run_id] = run_result

    return run_result


def get_run_result(run_id, run_results):
    """
    Retrieve a previously stored run result.
    """

    if run_id not in run_results:
        raise ValueError("Run result does not exist.")

    return run_results[run_id]
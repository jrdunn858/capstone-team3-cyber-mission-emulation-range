# Evaluation Framework — Test Result Schema

## Test Result Input

The Evaluation Framework receives the result of an executed test case from the Testing Center.

Each execution result contains:

* `testRunId` — identifies the test run the result belongs to.
* `testCaseId` — identifies the specific test case that was executed.
* `expectedOutcome` — describes the outcome that the test case is expected to produce.
* `observedOutcome` — describes the outcome that actually occurred.
* `executionStatus` — indicates whether the test completed successfully or was interrupted.

## Test Case Result

The Evaluation Framework produces a result containing:

* `testRunId`
* `testCaseId`
* `status`
* `reason`
* `timestamp`

The `testRunId` and `testCaseId` are retained so that each result can be associated with both the overall test run and the individual test case.

## Result Statuses

### PASS

A test receives `PASS` when the test execution completed and the observed outcome matches the expected outcome.

### FAIL

A test receives `FAIL` when the test execution completed but the observed outcome does not match the expected outcome.

### INTERRUPTED

A test receives `INTERRUPTED` when the test execution does not complete normally.

## Evaluation Criteria

The initial evaluation logic follows these rules:

1. If the execution did not complete, the result is `INTERRUPTED`.
2. If the execution completed and the observed outcome matches the expected outcome, the result is `PASS`.
3. If the execution completed and the observed outcome does not match the expected outcome, the result is `FAIL`.

## Example

An execution result might contain:

```json
{
  "testRunId": "RUN-001",
  "testCaseId": "TC-001",
  "expectedOutcome": "success",
  "observedOutcome": "success",
  "executionStatus": "completed"
}
```

This produces:

```json
{
  "testRunId": "RUN-001",
  "testCaseId": "TC-001",
  "status": "PASS",
  "reason": "Expected outcome was observed."
}
```

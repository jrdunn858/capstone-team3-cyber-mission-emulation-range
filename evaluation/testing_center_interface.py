from datetime import datetime, timezone

from evaluation.evaluation import evaluate_test_case


REQUIRED_FIELDS = {
    "testRunId",
    "testCaseId",
    "expectedOutcome",
    "observedOutcome",
    "executionStatus",
}


def _log_event(
    event_log,
    event,
    run_id=None,
    test_case_id=None,
    reason=None,
):
    """
    Record an event related to Testing Center integration.
    """

    entry = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "event": event,
        "testRunId": run_id,
        "testCaseId": test_case_id,
    }

    if reason is not None:
        entry["reason"] = reason

    event_log.append(entry)


def _validate_notification(notification):
    """
    Validate a test-complete notification before evaluating it.
    """

    if not isinstance(notification, dict):
        raise ValueError("Notification must be a dictionary.")

    missing_fields = REQUIRED_FIELDS - notification.keys()

    if missing_fields:
        missing = ", ".join(sorted(missing_fields))
        raise ValueError(f"Missing required fields: {missing}")

    if not notification["testRunId"]:
        raise ValueError("testRunId is required.")

    if not notification["testCaseId"]:
        raise ValueError("testCaseId is required.")

    if notification["executionStatus"] not in {
        "completed",
        "interrupted",
    }:
        raise ValueError("Invalid execution status.")


def handle_test_complete(
    notification,
    test_runs,
    evaluation_records,
    event_log,
):
    """
    Receive a test-complete notification from the Testing Center.

    The notification is validated, evaluated, and stored.
    Duplicate notifications are handled idempotently.
    """

    run_id = None
    test_case_id = None

    if isinstance(notification, dict):
        run_id = notification.get("testRunId")
        test_case_id = notification.get("testCaseId")

    try:
        _validate_notification(notification)

        run_id = notification["testRunId"]
        test_case_id = notification["testCaseId"]

        # Check whether this result has already been processed.
        for existing_result in evaluation_records:
            if (
                existing_result["testRunId"] == run_id
                and existing_result["testCaseId"] == test_case_id
            ):
                _log_event(
                    event_log,
                    "duplicate_notification_ignored",
                    run_id,
                    test_case_id,
                )

                return existing_result

        # Send the execution result through the existing
        # Evaluation Framework logic from 4.1.2.
        result = evaluate_test_case(
            notification,
            test_runs,
        )

        evaluation_records.append(result)

        _log_event(
            event_log,
            "test_complete_processed",
            run_id,
            test_case_id,
        )

        return result

    except ValueError as error:
        _log_event(
            event_log,
            "test_complete_rejected",
            run_id,
            test_case_id,
            str(error),
        )

        raise
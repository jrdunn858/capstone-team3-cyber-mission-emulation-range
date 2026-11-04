"""Tests for 4.4.4: attacker event logging and failure handling."""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import pytest
from ocmer.config import settings
from ocmer.services.attacker_event_log import AttackerEventLog
from ocmer.services.attacker_event_recorder import AttackerEventRecorder


# Import the project's existing Evaluation Framework.
PROJECT_ROOT = Path(__file__).resolve().parents[2]

if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from evaluation.evaluation import evaluate_test_case
from evaluation.run_evaluation import evaluate_run


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    """Event logs go in a temporary folder, not the repository's data folder."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    return tmp_path


def make_recorder(run_id="run-4-4-4"):
    """Create a recorder with an isolated event log."""
    log = AttackerEventLog(run_id)

    recorder = AttackerEventRecorder(
        run_id,
        event_log=log,
    )

    return recorder, log


def evaluate(
    run_id,
    test_case_id,
    expected="success",
    observed="success",
):
    """Use the existing Evaluation Framework to evaluate a test case."""
    return evaluate_test_case(
        {
            "testRunId": run_id,
            "testCaseId": test_case_id,
            "expectedOutcome": expected,
            "observedOutcome": observed,
            "executionStatus": "completed",
        },
        {
            run_id: ["TC-001", "TC-002"],
        },
    )


def test_representative_execution_produces_readable_log():
    """
    Positive:
    A representative test generates a readable attacker event log.
    Multiple attacker actions are distinguishable.
    """
    recorder, log = make_recorder()

    first_time = datetime(
        2026, 11, 2, 14, 0, tzinfo=timezone.utc
    )

    first = recorder.record_action_safely(
        "command_execution",
        source="attacker_execution",
        test_case_id="TC-001",
        detail="Executed a test command",
        timestamp=first_time,
    )

    second = recorder.record_action_safely(
        "file_read",
        source="attacker_execution",
        test_case_id="TC-002",
        detail="Read a test file",
        timestamp=first_time + timedelta(seconds=2),
    )

    # Evaluate the two test cases.
    evaluation_records = [
        evaluate(recorder.run_id, "TC-001"),
        evaluate(recorder.run_id, "TC-002"),
    ]

    overall = evaluate_run(
        recorder.run_id,
        ["TC-001", "TC-002"],
        evaluation_records,
        {},
    )

    # Reopen the log to verify persistence.
    reopened_log = AttackerEventLog(recorder.run_id)

    persisted_events = reopened_log.read_events()

    lines = log.path.read_text(
        encoding="utf-8"
    ).splitlines()

    assert first is not None
    assert second is not None

    assert persisted_events == [first, second]
    assert len(lines) == 2

    assert [
        json.loads(line)["action"]
        for line in lines
    ] == [
        "command_execution",
        "file_read",
    ]

    assert [
        json.loads(line)["test_case_id"]
        for line in lines
    ] == [
        "TC-001",
        "TC-002",
    ]

    assert (
        persisted_events[0].timestamp
        != persisted_events[1].timestamp
    )

    assert recorder.logging_failures == 0
    assert overall["status"] == "passed"


def test_disk_failure_does_not_abort_execution_or_change_evaluation(caplog):
    """
    Negative:
    A logging failure does not terminate execution or corrupt
    unrelated evaluation records.
    """
    recorder, log = make_recorder()

    # An evaluation result already exists.
    evaluation_records = [
        evaluate(recorder.run_id, "TC-001")
    ]

    existing_result = dict(evaluation_records[0])

    # Simulate an unavailable disk during attacker event logging.
    with patch.object(
        log,
        "append",
        side_effect=OSError("disk unavailable"),
    ):
        event = recorder.record_action_safely(
            "network_connection",
            source="attacker_execution",
            test_case_id="TC-002",
        )

    # Test execution and evaluation still continue.
    evaluation_records.append(
        evaluate(recorder.run_id, "TC-002")
    )

    run_result = evaluate_run(
        recorder.run_id,
        ["TC-001", "TC-002"],
        evaluation_records,
        {},
    )

    assert event is None
    assert recorder.logging_failures == 1

    # Failed logging is not recorded as successful.
    assert recorder.events == []
    assert not log.path.exists()

    # Failure was reported.
    assert "Attacker event log write failed" in caplog.text

    # Existing evaluation data remains unchanged.
    assert evaluation_records[0] == existing_result

    # Subsequent evaluation completed successfully.
    assert len(evaluation_records) == 2
    assert run_result["status"] == "passed"


def test_logger_recovers_after_one_failed_write():
    """
    A temporary failure does not prevent later attacker
    events from being saved.
    """
    recorder, log = make_recorder()

    original_append = log.append
    attempts = 0

    def intermittent_failure(event):
        nonlocal attempts

        attempts += 1

        if attempts == 1:
            raise OSError("temporary write failure")

        return original_append(event)

    with patch.object(
        log,
        "append",
        side_effect=intermittent_failure,
    ):
        failed = recorder.record_action_safely(
            "command_execution",
            source="attacker_execution",
        )

        succeeded = recorder.record_action_safely(
            "file_read",
            source="attacker_execution",
        )

    assert failed is None
    assert succeeded is not None

    assert recorder.logging_failures == 1
    assert recorder.events == [succeeded]

    assert log.read_events() == [succeeded]


@pytest.mark.parametrize(
    "action,timestamp",
    [
        ("unsupported_action", None),
        ("command_execution", None),
        ("command_execution", "invalid-timestamp"),
    ],
)
def test_malformed_action_is_rejected_without_stopping_execution(
    action,
    timestamp,
    caplog,
):
    """
    Invalid events must not become valid events, and must not
    be treated as disk logging failures, but they must not
    stop the test either.
    """
    recorder, log = make_recorder()

    result = recorder.record_action_safely(
        action,
        source="attacker_execution",
        timestamp=timestamp,
    )

    assert result is None
    assert recorder.rejected_events == 1
    assert recorder.logging_failures == 0
    assert recorder.events == []
    assert not log.path.exists()
    assert "Rejected attacker event" in caplog.text


def test_a_real_write_failure_is_counted_and_logged_with_the_action(caplog):
    """A failed write leaves a record of which action was lost."""
    recorder, log = make_recorder()

    # A folder where the log file should be.
    log.path.mkdir(parents=True)

    result = recorder.record_action_safely(
        "file_write",
        source="attacker_execution",
        test_case_id="TC-002",
        timestamp=datetime(2026, 11, 2, 14, 0, tzinfo=timezone.utc),
    )

    assert result is None
    assert recorder.logging_failures == 1
    assert recorder.rejected_events == 0
    assert recorder.events == []
    assert "file_write" in caplog.text
    assert "2026-11-02T14:00:00" in caplog.text


def test_safe_method_works_without_persistent_log():
    """The recorder still supports in-memory event recording."""
    recorder = AttackerEventRecorder("run-4-4-4")

    event = recorder.record_action_safely(
        "command_execution",
        source="attacker_execution",
    )

    assert event is not None
    assert recorder.events == [event]
    assert recorder.logging_failures == 0


def test_bad_log_path_does_not_abort_execution():
    """
    An invalid log path is treated as a logging failure,
    while event validation remains strict.
    """
    recorder, log = make_recorder()

    with patch.object(
        log,
        "append",
        side_effect=ValueError("unsafe log path"),
    ):
        result = recorder.record_action_safely(
            "file_read",
            source="attacker_execution",
        )

    assert result is None
    assert recorder.logging_failures == 1
    assert recorder.events == []

    # Unsupported actions are still rejected.
    assert (
        recorder.record_action_safely(
            "not_a_supported_action",
            source="attacker_execution",
        )
        is None
    )

    assert recorder.rejected_events == 1
    assert recorder.logging_failures == 1

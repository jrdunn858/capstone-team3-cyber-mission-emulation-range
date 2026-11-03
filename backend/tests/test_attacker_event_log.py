"""Acceptance and integration tests for Jira 4.4.1, 4.4.2 and 4.4.3."""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
from pydantic import ValidationError

from ocmer.api.schemas.runs import AttackerEvent
from ocmer.services.attacker_event_log import AttackerEventLog
from ocmer.services.attacker_event_recorder import AttackerEventRecorder


@pytest.fixture
def storage():
    with TemporaryDirectory() as directory:
        yield Path(directory)


def recorder_for(run_id, directory):
    log = AttackerEventLog(run_id, directory)
    recorder = AttackerEventRecorder(run_id, event_log=log)
    return recorder, log


def event_input(run_id="RUN-001", **overrides):
    fields = {
        "source": "attacker_execution",
        "run_id": run_id,
        "timestamp": "2026-11-02T14:30:00Z",
        "action": "command_execution",
        "test_case_id": "TC-001",
        "detail": "Executed an authorized test command",
    }
    fields.update(overrides)
    return fields


def test_supported_action_creates_timestamped_event_and_log(storage):
    recorder, log = recorder_for("RUN-001", storage)

    before = datetime.now(timezone.utc)

    event = recorder.record_action(
        "command_execution",
        source="attacker_execution",
    )

    after = datetime.now(timezone.utc)

    assert before <= event.timestamp <= after
    assert event.run_id == "RUN-001"
    assert len(recorder.events) == 1
    assert log.path.exists()
    assert log.read_events() == [event]


def test_multiple_actions_preserved_as_individual_json_lines(storage):
    recorder, log = recorder_for("RUN-001", storage)

    first = datetime(2026, 11, 2, 14, 0, tzinfo=timezone.utc)
    second = first + timedelta(seconds=2)

    a = recorder.record_action(
        "command_execution",
        source="attacker_execution",
        timestamp=first,
    )

    b = recorder.record_action(
        "file_read",
        source="attacker_execution",
        timestamp=second,
    )

    lines = log.path.read_text(encoding="utf-8").splitlines()

    assert len(lines) == 2

    assert [json.loads(line)["action"] for line in lines] == [
        "command_execution",
        "file_read",
    ]

    assert [json.loads(line)["timestamp"] for line in lines] == [
        "2026-11-02T14:00:00Z",
        "2026-11-02T14:00:02Z",
    ]

    assert log.read_events() == [a, b]


def test_events_are_separate_by_run(storage):
    first_recorder, first_log = recorder_for("RUN-001", storage)
    second_recorder, second_log = recorder_for("RUN-002", storage)

    first_recorder.record_action(
        "file_write",
        source="attacker_execution",
    )

    second_recorder.record_action(
        "network_connection",
        source="attacker_execution",
    )

    assert first_log.path != second_log.path
    assert len(first_log.read_events()) == 1
    assert first_log.read_events()[0].run_id == "RUN-001"
    assert len(second_log.read_events()) == 1
    assert second_log.read_events()[0].run_id == "RUN-002"


def test_log_is_readable_after_recorder_is_discarded(storage):
    recorder, log = recorder_for("RUN-001", storage)

    original = recorder.record_action(
        "data_transfer",
        source="attacker_execution",
    )

    del recorder, log

    assert AttackerEventLog(
        "RUN-001", storage
    ).read_events() == [original]


@pytest.mark.parametrize(
    "run_id",
    [
        "",
        " ",
        "../RUN-002",
        "RUN/002",
        "RUN\\002",
        ".",
        "..",
        "run id",
        "évent",
        "CON",
        "nul",
        "COM1",
        "LPT9",
        "a" * 101,
    ],
)
def test_invalid_run_id_rejected_before_creating_files(storage, run_id):
    with pytest.raises(ValueError):
        AttackerEventLog(run_id, storage)

    assert list(storage.iterdir()) == []


def test_wrong_run_id_cannot_write_to_another_runs_log(storage):
    first = AttackerEventLog("RUN-001", storage)
    second = AttackerEventLog("RUN-002", storage)

    with pytest.raises(ValueError, match="does not match"):
        first.append(event_input(run_id="RUN-002"))

    assert not first.path.exists()
    assert not second.path.exists()


def test_mismatched_recorder_and_event_log_rejected(storage):
    log = AttackerEventLog("RUN-002", storage)

    with pytest.raises(ValueError, match="does not match"):
        AttackerEventRecorder("RUN-001", event_log=log)

    assert list(storage.iterdir()) == []


@pytest.mark.parametrize(
    "bad_fields",
    [
        {"action": "unsupported_action"},
        {"action": ""},
        {"timestamp": None},
        {"timestamp": "invalid"},
        {"timestamp": "2026-11-02T14:30:00"},
        {"source": "system"},
        {"test_case_id": ""},
        {"unexpected": "field"},
    ],
)
def test_malformed_event_not_written(storage, bad_fields):
    log = AttackerEventLog("RUN-001", storage)

    with pytest.raises(ValidationError):
        log.append(event_input(**bad_fields))

    assert not log.path.exists()


def test_missing_timestamp_not_written(storage):
    log = AttackerEventLog("RUN-001", storage)

    fields = event_input()
    del fields["timestamp"]

    with pytest.raises(ValidationError):
        log.append(fields)

    assert not log.path.exists()


def test_missing_source_not_written(storage):
    log = AttackerEventLog("RUN-001", storage)

    fields = event_input()
    del fields["source"]

    with pytest.raises(ValidationError):
        log.append(fields)

    assert not log.path.exists()


def test_invalid_event_does_not_change_existing_log(storage):
    recorder, log = recorder_for("RUN-001", storage)

    original = recorder.record_action(
        "command_execution",
        source="attacker_execution",
    )

    before = log.path.read_bytes()

    with pytest.raises(ValidationError):
        recorder.record_action(
            "unsupported_action",
            source="attacker_execution",
        )

    assert log.path.read_bytes() == before
    assert recorder.events == [original]


def test_explicit_missing_timestamp_is_not_auto_generated(storage):
    recorder, log = recorder_for("RUN-001", storage)

    with pytest.raises(ValidationError):
        recorder.record_action(
            "command_execution",
            source="attacker_execution",
            timestamp=None,
        )

    assert not log.path.exists()
    assert recorder.events == []


def test_bad_source_from_recorder_not_written(storage):
    recorder, log = recorder_for("RUN-001", storage)

    with pytest.raises(ValidationError):
        recorder.record_action(
            "file_write",
            source="system",
        )

    assert not log.path.exists()
    assert recorder.events == []


def test_dashboard_event_can_be_validated_and_persisted(storage):
    log = AttackerEventLog("RUN-001", storage)

    event = AttackerEvent(
        run_id="RUN-001",
        action="network_connection",
        timestamp=datetime.now(timezone.utc),
        test_case_id=None,
    )

    log.append(event)

    assert log.read_events() == [event]

    assert json.loads(
        log.path.read_text(encoding="utf-8")
    )["source"] == "attacker_execution"


def test_unrecognized_input_type_rejected(storage):
    log = AttackerEventLog("RUN-001", storage)

    with pytest.raises(TypeError):
        log.append(["not", "an", "event"])

    assert not log.path.exists()


def test_malformed_disk_log_is_not_silently_accepted(storage):
    log = AttackerEventLog("RUN-001", storage)

    log.path.write_text(
        '{"timestamp": "invalid"}\n',
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="Malformed event"):
        log.read_events()


def test_other_runs_record_in_disk_log_is_not_accepted(storage):
    log = AttackerEventLog("RUN-001", storage)

    log.path.write_text(
        json.dumps(event_input(run_id="RUN-002")) + "\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="different run"):
        log.read_events()


def test_existing_log_reader_returns_empty_when_missing(storage):
    assert AttackerEventLog(
        "RUN-001", storage
    ).read_events() == []


def test_recorder_memory_not_updated_if_disk_write_fails(storage):
    recorder, log = recorder_for("RUN-001", storage)

    # Create a directory where the log file should be.
    log.path.mkdir()

    with pytest.raises(OSError):
        recorder.record_action(
            "command_execution",
            source="attacker_execution",
        )

    assert recorder.events == []


def test_database_compatible_run_ids_with_periods_are_allowed(storage):
    recorder, log = recorder_for("run.demo-001", storage)

    event = recorder.record_action(
        "command_execution",
        source="attacker_execution",
    )

    assert log.path.name.startswith("run.demo-001--")
    assert log.path.suffix == ".jsonl"
    assert log.read_events() == [event]


def test_longest_db_run_key_allowed(storage):
    key = "r" + "-" * 99

    recorder, log = recorder_for(key, storage)

    recorder.record_action(
        "file_read",
        source="attacker_execution",
    )

    assert log.path.exists()


def test_append_failure_does_not_create_memory_event(storage):
    recorder, log = recorder_for("RUN-001", storage)

    log.path.mkdir()

    with pytest.raises(OSError):
        recorder.record_action(
            "command_execution",
            source="attacker_execution",
        )

    assert recorder.events == []


def test_events_survive_restarting_recorder(storage):
    one, log = recorder_for("RUN-001", storage)

    first = one.record_action(
        "command_execution",
        source="attacker_execution",
    )

    del one

    two, _ = recorder_for("RUN-001", storage)

    second = two.record_action(
        "network_connection",
        source="attacker_execution",
    )

    assert log.read_events() == [first, second]


def test_run_ids_differing_only_by_case_never_share_file(storage):
    upper, upper_log = recorder_for("run-A", storage)
    lower, lower_log = recorder_for("run-a", storage)

    assert (
        upper_log.path.name.lower()
        != lower_log.path.name.lower()
    )

    upper.record_action(
        "command_execution",
        source="attacker_execution",
    )

    lower.record_action(
        "file_read",
        source="attacker_execution",
    )

    assert [
        e.action for e in upper_log.read_events()
    ] == ["command_execution"]

    assert [
        e.action for e in lower_log.read_events()
    ] == ["file_read"]
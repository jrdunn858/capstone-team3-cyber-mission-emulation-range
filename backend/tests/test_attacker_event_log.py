"""Acceptance and integration tests for Jira 4.4.1, 4.4.2 and 4.4.3."""

import json
from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from ocmer.api.schemas.runs import AttackerEvent
from ocmer.config import settings
from ocmer.services.attacker_event_log import AttackerEventLog
from ocmer.services.attacker_event_recorder import AttackerEventRecorder
from ocmer.services.event_log import event_log_path


@pytest.fixture
def storage(tmp_path, monkeypatch):
    """Event logs go in a temporary folder, not the repository's data folder."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    return tmp_path


def recorder_for(run_id):
    log = AttackerEventLog(run_id)
    recorder = AttackerEventRecorder(run_id, event_log=log)
    return recorder, log


def event_input(run_id="run-001", **overrides):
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
    recorder, log = recorder_for("run-001")

    before = datetime.now(timezone.utc)

    event = recorder.record_action(
        "command_execution",
        source="attacker_execution",
    )

    after = datetime.now(timezone.utc)

    assert before <= event.timestamp <= after
    assert event.run_id == "run-001"
    assert len(recorder.events) == 1
    assert log.path.exists()
    assert log.read_events() == [event]


def test_multiple_actions_preserved_as_individual_json_lines(storage):
    recorder, log = recorder_for("run-001")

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
    first_recorder, first_log = recorder_for("run-001")
    second_recorder, second_log = recorder_for("run-002")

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
    assert first_log.read_events()[0].run_id == "run-001"
    assert len(second_log.read_events()) == 1
    assert second_log.read_events()[0].run_id == "run-002"


def test_log_is_readable_after_recorder_is_discarded(storage):
    recorder, log = recorder_for("run-001")

    original = recorder.record_action(
        "data_transfer",
        source="attacker_execution",
    )

    del recorder, log

    assert AttackerEventLog("run-001").read_events() == [original]


@pytest.mark.parametrize(
    "run_id",
    [
        "",
        " ",
        "../run-002",
        "run/002",
        "run\\002",
        ".",
        "..",
        "run id",
        "évent",
        "RUN-001",
        "run.1",
    ],
)
def test_invalid_run_id_rejected_before_creating_files(storage, run_id):
    with pytest.raises(ValueError):
        AttackerEventLog(run_id)

    assert list(storage.iterdir()) == []


def test_wrong_run_id_cannot_write_to_another_runs_log(storage):
    first = AttackerEventLog("run-001")
    second = AttackerEventLog("run-002")

    with pytest.raises(ValueError, match="does not match"):
        first.append(event_input(run_id="run-002"))

    assert not first.path.exists()
    assert not second.path.exists()


def test_mismatched_recorder_and_event_log_rejected(storage):
    log = AttackerEventLog("run-002")

    with pytest.raises(ValueError, match="does not match"):
        AttackerEventRecorder("run-001", event_log=log)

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
    log = AttackerEventLog("run-001")

    with pytest.raises(ValidationError):
        log.append(event_input(**bad_fields))

    assert not log.path.exists()


def test_missing_timestamp_not_written(storage):
    log = AttackerEventLog("run-001")

    fields = event_input()
    del fields["timestamp"]

    with pytest.raises(ValidationError):
        log.append(fields)

    assert not log.path.exists()


def test_missing_source_not_written(storage):
    log = AttackerEventLog("run-001")

    fields = event_input()
    del fields["source"]

    with pytest.raises(ValidationError):
        log.append(fields)

    assert not log.path.exists()


def test_invalid_event_does_not_change_existing_log(storage):
    recorder, log = recorder_for("run-001")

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
    recorder, log = recorder_for("run-001")

    with pytest.raises(ValidationError):
        recorder.record_action(
            "command_execution",
            source="attacker_execution",
            timestamp=None,
        )

    assert not log.path.exists()
    assert recorder.events == []


def test_bad_source_from_recorder_not_written(storage):
    recorder, log = recorder_for("run-001")

    with pytest.raises(ValidationError):
        recorder.record_action(
            "file_write",
            source="system",
        )

    assert not log.path.exists()
    assert recorder.events == []


def test_dashboard_event_can_be_validated_and_persisted(storage):
    log = AttackerEventLog("run-001")

    event = AttackerEvent(
        run_id="run-001",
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
    log = AttackerEventLog("run-001")

    with pytest.raises(TypeError):
        log.append(["not", "an", "event"])

    assert not log.path.exists()


def test_a_bad_line_does_not_hide_the_rest_of_the_log(storage, caplog):
    recorder, log = recorder_for("run-001")

    first = recorder.record_action(
        "command_execution",
        source="attacker_execution",
    )

    with log.path.open("ab") as stream:
        stream.write(b'{"timestamp": "invalid"}\n')

    second = recorder.record_action(
        "file_read",
        source="attacker_execution",
    )

    assert log.read_events() == [first, second]
    assert "line 2" in caplog.text


def test_another_runs_event_in_the_log_is_skipped(storage):
    log = AttackerEventLog("run-001")

    log.path.parent.mkdir(parents=True)
    log.path.write_text(
        json.dumps(event_input(run_id="run-002")) + "\n",
        encoding="utf-8",
    )

    assert log.read_events() == []


def test_existing_log_reader_returns_empty_when_missing(storage):
    assert AttackerEventLog("run-001").read_events() == []


def test_recorder_memory_not_updated_if_disk_write_fails(storage):
    recorder, log = recorder_for("run-001")

    # Create a directory where the log file should be.
    log.path.mkdir(parents=True)

    with pytest.raises(OSError):
        recorder.record_action(
            "command_execution",
            source="attacker_execution",
        )

    assert recorder.events == []


def test_the_log_is_the_file_the_dashboard_api_reads(storage):
    log = AttackerEventLog("run-001")

    assert log.path == event_log_path("run-001")
    assert log.path == storage / "runs" / "run-001" / "events.jsonl"


def test_longest_db_run_key_allowed(storage):
    key = "r" + "-" * 99

    recorder, log = recorder_for(key)

    recorder.record_action(
        "file_read",
        source="attacker_execution",
    )

    assert log.path.exists()


def test_append_failure_does_not_create_memory_event(storage):
    recorder, log = recorder_for("run-001")

    log.path.mkdir(parents=True)

    with pytest.raises(OSError):
        recorder.record_action(
            "command_execution",
            source="attacker_execution",
        )

    assert recorder.events == []


def test_events_survive_restarting_recorder(storage):
    one, log = recorder_for("run-001")

    first = one.record_action(
        "command_execution",
        source="attacker_execution",
    )

    del one

    two, _ = recorder_for("run-001")

    second = two.record_action(
        "network_connection",
        source="attacker_execution",
    )

    assert log.read_events() == [first, second]


def test_a_cut_off_write_does_not_damage_the_next_event(storage):
    recorder, log = recorder_for("run-001")

    first = recorder.record_action(
        "command_execution",
        source="attacker_execution",
    )

    # What a write that fails part way leaves behind: a line with no newline.
    with log.path.open("ab") as stream:
        stream.write(b'{"source": "attacker_execution", "run_id": "run-0')

    second = recorder.record_action(
        "file_read",
        source="attacker_execution",
    )

    assert log.read_events() == [first, second]
    assert len(log.path.read_bytes().splitlines()) == 3

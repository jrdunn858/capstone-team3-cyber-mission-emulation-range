"""Reading a run's attacker event log, data/runs/<run_id>/events.jsonl (5.3.2)."""

import json
import logging
from datetime import UTC, datetime

import pytest

from ocmer.config import settings
from ocmer.services.event_log import event_log_path, read_events


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    """Event logs go in a temporary folder, not the repository's data folder."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    return tmp_path


def event(timestamp, action="event_a", run_id="run-0001", test_case_id="tc-01", detail=None):
    fields = {"timestamp": timestamp, "run_id": run_id, "test_case_id": test_case_id, "action": action}
    return json.dumps({**fields, "detail": detail})


def write_log(content, run_id="run-0001"):
    """Write the log exactly as given, so a test controls every newline."""
    path = event_log_path(run_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content.encode("utf-8"))


def lines(*lines):
    return "".join(f"{line}\n" for line in lines)


def actions(events):
    return [event.action for event in events]


def test_the_log_is_in_the_runs_own_folder(data_dir):
    assert event_log_path("run-0001") == data_dir / "runs" / "run-0001" / "events.jsonl"


@pytest.mark.parametrize(
    "run_id", ["../run-0002", "run-0001/../../x", "..", "", "Run-0001", "run.0001", "-run", "run-0001\n", "c:x"]
)
def test_a_run_id_that_breaks_the_range_id_rule_is_rejected(run_id):
    with pytest.raises(ValueError, match="not a valid run ID"):
        event_log_path(run_id)


def test_a_run_without_a_log_has_no_events():
    assert read_events("run-0001") == []


def test_an_empty_log_has_no_events():
    write_log("")

    assert read_events("run-0001") == []


def test_every_field_is_read():
    write_log(lines(event("2026-10-28T14:02:11Z", "event_a", test_case_id="tc-02", detail="detail a")))

    [read] = read_events("run-0001")

    assert read.model_dump() == {
        "timestamp": datetime(2026, 10, 28, 14, 2, 11, tzinfo=UTC),
        "run_id": "run-0001",
        "test_case_id": "tc-02",
        "action": "event_a",
        "detail": "detail a",
    }


def test_test_case_id_and_detail_can_be_null():
    write_log(lines(event("2026-10-28T14:02:11Z", test_case_id=None, detail=None)))

    [read] = read_events("run-0001")

    assert read.test_case_id is None and read.detail is None


def test_events_come_back_oldest_first():
    write_log(
        lines(
            event("2026-10-28T14:02:30Z", "event_c"),
            event("2026-10-28T14:02:10Z", "event_a"),
            event("2026-10-28T14:02:20Z", "event_b"),
        )
    )

    assert actions(read_events("run-0001")) == ["event_a", "event_b", "event_c"]


def test_events_at_the_same_time_stay_in_the_order_they_were_written():
    write_log(
        lines(
            event("2026-10-28T14:02:20Z", "event_c"),
            event("2026-10-28T14:02:10Z", "event_b"),
            event("2026-10-28T14:02:10Z", "event_a"),
            event("2026-10-28T14:02:20Z", "event_d"),
        )
    )

    assert actions(read_events("run-0001")) == ["event_b", "event_a", "event_c", "event_d"]


def test_times_in_other_time_zones_are_put_in_order_and_returned_in_utc():
    write_log(
        lines(
            event("2026-10-28T10:02:30-04:00", "event_b"),  # 14:02:30 UTC
            event("2026-10-28T15:02:10+01:00", "event_a"),  # 14:02:10 UTC
        )
    )

    events = read_events("run-0001")

    assert actions(events) == ["event_a", "event_b"]
    assert [e.timestamp for e in events] == [
        datetime(2026, 10, 28, 14, 2, 10, tzinfo=UTC),
        datetime(2026, 10, 28, 14, 2, 30, tzinfo=UTC),
    ]
    assert all(e.timestamp.tzinfo is UTC for e in events)


def test_a_line_still_being_written_is_left_out_until_it_ends(caplog):
    finished = event("2026-10-28T14:02:10Z", "event_a")
    in_progress = event("2026-10-28T14:02:20Z", "event_b")

    write_log(lines(finished) + in_progress[:20])
    assert actions(read_events("run-0001")) == ["event_a"]

    # The whole line is there, but not its newline yet.
    write_log(lines(finished) + in_progress)
    assert actions(read_events("run-0001")) == ["event_a"]

    write_log(lines(finished, in_progress))
    assert actions(read_events("run-0001")) == ["event_a", "event_b"]

    assert caplog.records == []  # an unfinished line is expected, so it isn't a problem to log


def test_windows_line_endings_are_read_the_same():
    first, second = event("2026-10-28T14:02:10Z", "event_a"), event("2026-10-28T14:02:20Z", "event_b")
    write_log(f"{first}\r\n{second}\r\n")

    assert actions(read_events("run-0001")) == ["event_a", "event_b"]


def test_bad_lines_are_skipped_and_logged_and_the_rest_are_returned(caplog):
    write_log(
        lines(
            event("2026-10-28T14:02:10Z", "event_a"),
            "not json",
            json.dumps({"timestamp": "2026-10-28T14:02:11Z", "run_id": "run-0001", "test_case_id": None}),
            "",
            event("2026-10-28T14:02:12", "event_x"),  # no time zone
            event("2026-10-28T14:02:13Z", "event_y", run_id="run-0002"),
            event("not a time", "event_z"),
            event("2026-10-28T14:02:20Z", "event_b"),
        )
    )

    with caplog.at_level(logging.WARNING, logger="ocmer.events"):
        events = read_events("run-0001")

    assert actions(events) == ["event_a", "event_b"]
    [record] = caplog.records
    message = record.getMessage()
    assert message.startswith("Skipped 5 line(s) of ")
    assert str(event_log_path("run-0001")) in message
    assert "line 2 (Invalid JSON" in message
    assert "line 3 (action: Field required)" in message
    assert "line 5 (timestamp has no time zone)" in message
    assert "line 6 (run_id is 'run-0002')" in message
    assert "line 7 (timestamp: " in message
    assert "line 4" not in message  # a blank line is ignored without a warning


def test_a_line_that_is_not_utf8_is_skipped():
    write_log(lines(event("2026-10-28T14:02:10Z", "event_a")))
    with event_log_path("run-0001").open("ab") as log:
        log.write(b"\xff\xfe\n")

    assert actions(read_events("run-0001")) == ["event_a"]


def test_a_bad_run_id_is_rejected_before_any_file_is_read(data_dir):
    (data_dir / "secret.jsonl").write_text(lines(event("2026-10-28T14:02:10Z")), encoding="utf-8")

    with pytest.raises(ValueError):
        read_events("../../secret.jsonl")

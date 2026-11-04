# Attacker Events (Jira 4.4.1–4.4.4)

## Purpose

An attacker event represents a supported attacker action emitted by
the Testing Center during a test run.

An event does not necessarily indicate that an attack succeeded.

Docker lifecycle events, CPU and memory samples, and unrelated
system activity must not be classified as attacker events.

## 4.4.1 — Attacker Event Format

The authoritative validation schema is `AttackerEventInput` in:

`backend/src/ocmer/services/attacker_events.py`

Each attacker event contains:

| Field | Required | Description |
| --- | --- | --- |
| source | Yes | Must equal attacker_execution |
| run_id | Yes | Identifies the execution run |
| timestamp | Yes | Timezone-aware event timestamp |
| action | Yes | Supported attacker action |
| test_case_id | No | Associated test case |
| detail | No | Additional action description |

### Supported Attacker Actions

- exploit_attempt
- command_execution
- network_connection
- file_read
- file_write
- credential_access
- privilege_escalation
- persistence_attempt
- data_transfer

### Example Event

```json
{
  "source": "attacker_execution",
  "run_id": "run-001",
  "timestamp": "2026-11-02T14:30:00Z",
  "action": "command_execution",
  "test_case_id": "TC-001",
  "detail": "Authorized test command executed"
}
```

Invalid action types, missing required fields, malformed timestamps,
and non-attacker sources are rejected during validation.

## 4.4.2 — Timestamped Event Generation

`AttackerEventRecorder` generates validated events during
test execution.

File:

`backend/src/ocmer/services/attacker_event_recorder.py`

Each successful call to `record_action()` creates one event.

When a timestamp is not supplied, the recorder generates a
timezone-aware UTC timestamp.

Invalid actions and timestamps are rejected without recording
an event.

The recorder maintains an in-memory list of events and can
optionally persist events to a run-specific log.

## 4.4.3 — Run-Specific Event Storage

`AttackerEventLog` adds validated events to the run's event log.

File:

`backend/src/ocmer/services/attacker_event_log.py`

A run's event log is the file the dashboard reads:

`data/runs/<run_id>/events.jsonl`

It's in JSON Lines format, with one event per line. See "Writing a run's
attacker events" in `docs/api/dashboard-api.md`, which defines the
location and the format and explains how the file is read.

### Storage Behavior

- Valid events are appended to the correct run's file.
- Previously recorded events are preserved.
- Files can be read during and after execution.
- Run IDs that break the run ID rule are rejected.
- Events belonging to another run cannot be written.
- Malformed events are rejected before writing.
- Failed disk writes do not create successful in-memory records.
- If a write was cut off part way, the next event starts on a new line,
  so only the unfinished line is lost.

### Example Usage

```python
from ocmer.services.attacker_event_log import AttackerEventLog
from ocmer.services.attacker_event_recorder import AttackerEventRecorder

log = AttackerEventLog("run-001")

recorder = AttackerEventRecorder(
    "run-001",
    event_log=log,
)

recorder.record_action_safely(
    "command_execution",
    source="attacker_execution",
    test_case_id="tc-01",
    detail="Authorized test command executed",
)

recorder.record_action_safely(
    "file_read",
    source="attacker_execution",
    test_case_id="tc-02",
)

print(log.path)
print(log.read_events())
```

## 4.4.4 — Logging Failure Handling

`record_action_safely()` keeps a logging problem from stopping a test.
It returns the event, or `None` if the event wasn't recorded:

- A rejected event (for example, an unsupported action) never becomes a
  valid event. It's counted in `rejected_events` and logged.
- A failed write is counted in `logging_failures` and logged with the
  action and timestamp. The event isn't kept in memory.

`record_action()` does the same recording but raises both kinds of error.

## Integration Notes

The Testing Center must call `record_action_safely()` when an actual
supported attacker action occurs.

The Testing Center must also verify that the supplied run ID
exists in the shared run database before creating the logger.

These modules do not automatically intercept attack commands
or authenticate event producers.

`GET /api/runs/{run_id}/events` reads the same file, so recorded events
appear on the run's page in the dashboard.

Cleanup results are recorded separately, with `record_cleanup` in
`backend/src/ocmer/db/runs.py`.

The existing `.gitignore` excludes generated data files,
so attacker event logs should not be committed.

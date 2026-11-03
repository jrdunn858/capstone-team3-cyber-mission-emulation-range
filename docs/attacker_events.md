# Attacker Events (Jira 4.4.1–4.4.3)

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

`AttackerEventLog` provides persistent event storage.

File:

`backend/src/ocmer/services/attacker_event_log.py`

Events are stored in JSON Lines format, with one event
per line.

The default storage directory is:

`data/attacker_events/`

Each run receives a separate file named using its run ID
and a hash.

For example:

`run-001--<hash>.jsonl`

The hash prevents case-insensitive Windows filenames
from causing different run IDs to share a log.

### Storage Behavior

- Valid events are appended to the correct run's file.
- Previously recorded events are preserved.
- Files can be read after execution finishes.
- Invalid run IDs are rejected.
- Events belonging to another run cannot be written.
- Malformed events are rejected before writing.
- Failed disk writes do not create successful in-memory records.

### Example Usage

```python
from ocmer.services.attacker_event_log import AttackerEventLog
from ocmer.services.attacker_event_recorder import AttackerEventRecorder

log = AttackerEventLog("run-001")

recorder = AttackerEventRecorder(
    "run-001",
    event_log=log,
)

recorder.record_action(
    "command_execution",
    source="attacker_execution",
    test_case_id="TC-001",
    detail="Authorized test command executed",
)

recorder.record_action(
    "file_read",
    source="attacker_execution",
    test_case_id="TC-002",
)

print(log.path)
print(log.read_events())
```

### Integration Notes

The Testing Center must call `record_action()` when an actual
supported attacker action occurs.

The Testing Center must also verify that the supplied run ID
exists in the shared run database before creating the logger.

These modules do not automatically intercept attack commands
or authenticate event producers.

The dashboard API can later read events through:

`GET /api/runs/{run_id}/events`

Connecting this endpoint is a separate task.

The existing `.gitignore` excludes generated data files,
so attacker event logs should not be committed.
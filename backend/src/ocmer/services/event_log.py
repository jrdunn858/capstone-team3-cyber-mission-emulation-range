"""Each run's attacker event log (4.4), read by the dashboard API (5.3.2).

A run's events are in one file, ``data/runs/<run_id>/events.jsonl``. It is JSON Lines: each line
is one event, the JSON of an AttackerEvent (``event.model_dump_json()`` writes one), ending in a
newline. The Testing Center adds a line for each attacker action while the run executes, with
AttackerEventRecorder (4.4.3), and GET /api/runs/{run_id}/events reads the file.

Reading never lets one line hide the rest of the log:

- A run with no file has no events.
- A line counts once its newline is written, so a line still being written is left out until
  it's finished.
- A line that isn't a valid event, has a time without a time zone, or names another run is
  skipped, and the skipped line numbers are logged. Blank lines are ignored.
"""

import logging
from datetime import UTC
from pathlib import Path

from pydantic import ValidationError

from ocmer.api.schemas.runs import AttackerEvent
from ocmer.config import settings
from ocmer.services.range_lifecycle import _RANGE_ID_PATTERN  # run IDs follow it too (migration 0004)

logger = logging.getLogger("ocmer.events")

EVENT_LOG_NAME = "events.jsonl"


def is_run_id(run_id: object) -> bool:
    """Whether run_id can name a run's files: run IDs follow the range ID rule (migration 0004)."""
    return isinstance(run_id, str) and _RANGE_ID_PATTERN.fullmatch(run_id) is not None


def event_log_path(run_id: str) -> Path:
    """Where the run's event log is: ``data/runs/<run_id>/events.jsonl``.

    Raises ValueError for an ID that breaks the range ID rule, so an ID like ``../run-0002`` can't
    reach another run's file.
    """
    if not is_run_id(run_id):
        raise ValueError(f"{run_id!r} is not a valid run ID")
    return Path(settings.data_dir) / "runs" / run_id / EVENT_LOG_NAME


def _problem(error: ValidationError) -> str:
    """The first thing wrong with a line, e.g. "action: Field required"."""
    first = error.errors()[0]
    field = ".".join(str(part) for part in first["loc"])
    return f"{field}: {first['msg']}" if field else first["msg"]


def read_events(run_id: str) -> list[AttackerEvent]:
    """The run's attacker events, oldest first, with times in UTC. Empty if the run has no event log.

    Events with the same time stay in the order they were written.
    """
    path = event_log_path(run_id)
    try:
        content = path.read_bytes()
    except FileNotFoundError:
        return []

    # Everything after the last newline is a line that hasn't been finished yet.
    finished, _, _ = content.rpartition(b"\n")
    events = []
    skipped = []
    for number, line in enumerate(finished.split(b"\n"), start=1):
        if not line.strip():
            continue
        try:
            event = AttackerEvent.model_validate_json(line)
        except ValidationError as error:
            skipped.append(f"line {number} ({_problem(error)})")
            continue
        if event.timestamp.utcoffset() is None:
            skipped.append(f"line {number} (timestamp has no time zone)")
        elif event.run_id != run_id:
            skipped.append(f"line {number} (run_id is {event.run_id!r})")
        else:
            events.append(event.model_copy(update={"timestamp": event.timestamp.astimezone(UTC)}))

    if skipped:
        logger.warning("Skipped %d line(s) of %s: %s", len(skipped), path, "; ".join(skipped))
    # A stable sort, so events with the same time keep the order they were written in.
    events.sort(key=lambda event: event.timestamp)
    return events

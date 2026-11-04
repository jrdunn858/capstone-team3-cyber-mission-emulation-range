"""Append validated attacker events to a run's event log (4.4.3).

A run's event log is the file the dashboard API reads, data/runs/<run_id>/events.jsonl.
ocmer.services.event_log defines where it is and how it's read, and
docs/api/dashboard-api.md describes the format.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Mapping

from ocmer.api.schemas.runs import AttackerEvent
from ocmer.services.attacker_events import AttackerEventInput
from ocmer.services.event_log import event_log_path, read_events


class AttackerEventLog:
    """Persistent, run-specific log of validated attacker actions."""

    def __init__(self, run_id: str) -> None:
        # Raises ValueError for an ID that breaks the run ID rule, so a
        # bad ID can't reach another run's file.
        self.path = event_log_path(run_id)
        self.run_id = run_id

    def append(
        self,
        event: AttackerEventInput
        | AttackerEvent
        | Mapping[str, Any],
    ) -> Path:
        """Validate and append one event to this run's log."""

        if isinstance(event, AttackerEventInput):
            payload = event.model_dump()

        elif isinstance(event, AttackerEvent):
            payload = {
                "source": "attacker_execution",
                **event.model_dump(),
            }

        elif isinstance(event, Mapping):
            payload = dict(event)

        else:
            raise TypeError(
                "event must be an attacker event or event mapping"
            )

        # Reject malformed events before writing.
        validated = AttackerEventInput.model_validate(payload)

        if validated.run_id != self.run_id:
            raise ValueError(
                "Event run_id does not match this run's log."
            )

        self.path.parent.mkdir(parents=True, exist_ok=True)

        line = validated.model_dump_json().encode("utf-8") + b"\n"

        # Append rather than overwrite existing events. A write that was
        # cut off (for example, on a full disk) leaves a line with no
        # newline. End that line first, so a reader skips only that line
        # and not this event too.
        with self.path.open("a+b") as stream:
            size = stream.seek(0, os.SEEK_END)

            if size > 0:
                stream.seek(size - 1)

                if stream.read(1) != b"\n":
                    line = b"\n" + line

            stream.write(line)

        return self.path

    def read_events(self) -> list[AttackerEvent]:
        """The events saved so far, read the way the dashboard API reads them."""

        return read_events(self.run_id)

"""Epic 4.7.2: append observed target events to a separate, run-specific log.

Never put environment observations into events.jsonl, which is reserved for
attacker actions. Invalid/mismatched events are rejected before writing.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Mapping

from ocmer.config import settings
from ocmer.services.environment_events import EnvironmentEvent, validate_environment_event
from ocmer.services.event_log import event_log_path
from ocmer.services.run_keys import is_valid_run_key


class EnvironmentEventLog:
    def __init__(self, run_id: str, *, data_dir: Path | None = None) -> None:
        # Share the attacker's validated run-directory convention, including
        # its strict path-traversal protection.
        if not is_valid_run_key(run_id) or len(run_id) <= len("run-"):
            raise ValueError("A valid run ID is required")
        event_log_path(run_id)
        self.run_id = run_id
        root = Path(data_dir) if data_dir is not None else Path(settings.data_dir)
        self.path = root / "runs" / run_id / "environment_events.jsonl"

    def append(self, event: EnvironmentEvent | Mapping[str, Any]) -> Path:
        if isinstance(event, Mapping):
            validated = validate_environment_event(event)
        elif hasattr(event, "model_dump"):
            validated = validate_environment_event(event.model_dump(exclude_computed_fields=True))
        else:
            raise TypeError("Expected a validated environment event or event mapping")
        if validated.run_id != self.run_id:
            raise ValueError("Environment event belongs to another run")

        line = validated.model_dump_json(exclude_computed_fields=True).encode("utf-8") + b"\n"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # An interrupted write must not hide the next valid line.
        with self.path.open("a+b") as stream:
            end = stream.seek(0, os.SEEK_END)
            if end:
                stream.seek(end - 1)
                if stream.read(1) != b"\n":
                    line = b"\n" + line
            stream.write(line)
        return self.path

    def read(self) -> list[EnvironmentEvent]:
        """Read only complete, valid lines belonging to this run."""
        try:
            content = self.path.read_bytes()
        except FileNotFoundError:
            return []
        finished, _, _ = content.rpartition(b"\n")
        events: list[EnvironmentEvent] = []
        for line in finished.split(b"\n"):
            if not line.strip():
                continue
            try:
                event = validate_environment_event(json.loads(line))
                if event.run_id == self.run_id:
                    events.append(event)
            except (ValueError, TypeError):
                # A malformed/interrupted record must not hide later evidence.
                continue
        return events

"""Append and read validated attacker events in a separate JSONL file per run."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Mapping

from pydantic import ValidationError

from ocmer.api.schemas.runs import AttackerEvent
from ocmer.services.attacker_events import AttackerEventInput


# Keep in sync with the PostgreSQL run_key constraint:
# ^[A-Za-z0-9][A-Za-z0-9._-]*$, varchar(100).
_RUN_ID_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}\Z")

_WINDOWS_RESERVED_NAMES = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{i}" for i in range(1, 10)}
    | {f"LPT{i}" for i in range(1, 10)}
)

_DEFAULT_LOG_DIR = (
    Path(__file__).resolve().parents[4]
    / "data"
    / "attacker_events"
)


class AttackerEventLog:
    """Persistent, run-specific log of validated attacker actions."""

    def __init__(
        self,
        run_id: str,
        log_dir: str | Path | None = None,
    ) -> None:
        if (
            not isinstance(run_id, str)
            or _RUN_ID_PATTERN.fullmatch(run_id) is None
            or run_id.split(".", maxsplit=1)[0].upper()
            in _WINDOWS_RESERVED_NAMES
        ):
            raise ValueError(
                "run_id must match the database run_key format "
                "(ASCII letters, digits, dots, hyphens or underscores; "
                "max 100), and must not be a reserved Windows filename."
            )

        self.run_id = run_id
        self.log_dir = (
            Path(log_dir) if log_dir is not None else _DEFAULT_LOG_DIR
        )

    @property
    def path(self) -> Path:
        """Return this run's unique log file path."""

        directory = self.log_dir.resolve()

        # Distinguish run-A from run-a on Windows.
        digest = hashlib.sha256(
            self.run_id.encode("ascii")
        ).hexdigest()[:20]

        target = (
            directory / f"{self.run_id}--{digest}.jsonl"
        ).resolve()

        if target.parent != directory:
            raise ValueError(
                "Event log path resolves outside the log directory."
            )

        return target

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

        path = self.path
        path.parent.mkdir(parents=True, exist_ok=True)

        line = validated.model_dump_json() + "\n"

        # Append rather than overwrite existing events.
        with path.open(
            "a",
            encoding="utf-8",
            newline="\n",
        ) as stream:
            stream.write(line)

        return path

    def read_events(self) -> list[AttackerEvent]:
        """Read saved events using the existing dashboard schema."""

        path = self.path

        if not path.exists():
            return []

        events: list[AttackerEvent] = []

        with path.open("r", encoding="utf-8") as stream:
            for line_number, line in enumerate(stream, start=1):
                try:
                    parsed = json.loads(line)
                    validated = AttackerEventInput.model_validate(
                        parsed
                    )

                except (
                    json.JSONDecodeError,
                    ValidationError,
                    TypeError,
                ) as exc:
                    raise ValueError(
                        f"Malformed event in {path.name}, "
                        f"line {line_number}."
                    ) from exc

                if validated.run_id != self.run_id:
                    raise ValueError(
                        f"Event belongs to a different run "
                        f"in {path.name}, line {line_number}."
                    )

                events.append(validated.to_api_event())

        return events
"""Epic 4.7.3: retrieve and persist environment observations for real runs.

EnvironmentEventLog (4.7.2) owns the run-specific JSONL file. This service
checks membership in PostgreSQL before providing an application-level read or
write operation, as the existing attacker-event API does for reads.

The run pipeline's 4.7.2 collector already writes only after a run is created
in PostgreSQL. Future code that appends events outside that lifecycle should
use ``persist_environment_event`` instead of writing a JSONL file directly.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping

import psycopg

from ocmer.db.run_queries import run_exists
from ocmer.db.runs import RunNotFound
from ocmer.services.environment_event_log import EnvironmentEventLog
from ocmer.services.environment_events import EnvironmentEvent, validate_environment_event


def _require_run(conn: psycopg.Connection, run_id: str) -> None:
    """Don't return or write records unless PostgreSQL owns this run ID."""
    if not run_exists(conn, run_id):
        raise RunNotFound(f"Run {run_id} not found")


def persist_environment_event(
    conn: psycopg.Connection,
    event: EnvironmentEvent | Mapping[str, Any],
    *,
    data_dir: Path | None = None,
) -> Path:
    """Append one validated observation only if its run exists.

    Reject a missing/malformed run ID before writing. Reject an otherwise
    well-formed but unknown run ID even if a file under that name exists.
    """
    if isinstance(event, Mapping):
        validated = validate_environment_event(event)
    elif hasattr(event, "model_dump"):
        # Revalidate models too: a model_copy(update=...) may bypass Pydantic.
        validated = validate_environment_event(event.model_dump(exclude_computed_fields=True))
    else:
        raise TypeError("Expected an environment event or event mapping")

    log = EnvironmentEventLog(validated.run_id, data_dir=data_dir)
    _require_run(conn, validated.run_id)
    return log.append(validated)


def get_run_environment_events(
    conn: psycopg.Connection,
    run_id: str,
    *,
    data_dir: Path | None = None,
) -> list[EnvironmentEvent]:
    """Return only valid observations for this real run, or raise RunNotFound.

    A real run with no environment log returns []; a missing run returns 404
    at the API layer even if someone manually created an orphan JSONL file.
    Events claiming another run ID inside this file are not returned.
    """
    _require_run(conn, run_id)
    return EnvironmentEventLog(run_id, data_dir=data_dir).read()

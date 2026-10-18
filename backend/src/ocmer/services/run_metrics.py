
"""SQLite persistence for per-run timing and resource metrics."""

import math
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path


def _utc_timestamp(value):
    """Convert a timezone-aware datetime to a UTC ISO timestamp."""

    if value is None:
        return None

    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("Timestamps must be timezone-aware datetime values.")

    return value.astimezone(timezone.utc).isoformat()


def _nonnegative(value, name):
    """Validate that a measurement is nonnegative or None."""

    if value is None:
        return None

    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or value < 0
    ):
        raise ValueError(f"{name} must be a nonnegative number or None.")

    return float(value)


class RunMetricsStore:
    """Store and retrieve run metrics using SQLite."""

    def __init__(self, db_path, run_exists):
        """
        Initialize metrics storage.

        run_exists(run_id) checks whether a test run exists.
        """

        self.db_path = Path(db_path)
        self.run_exists = run_exists

        self.db_path.parent.mkdir(parents=True, exist_ok=True)

        # Create the metrics table if it doesn't exist.
        with closing(sqlite3.connect(self.db_path)) as connection, connection:
            connection.execute("""
                CREATE TABLE IF NOT EXISTS run_metrics (
                    run_id TEXT PRIMARY KEY,
                    started_at TEXT,
                    ended_at TEXT,
                    duration_seconds REAL,
                    peak_cpu_percent REAL,
                    peak_memory_mb REAL
                )
            """)

    def save_metrics(self, run_id, metrics):
        """Validate and store metrics for an existing test run."""

        # Check that the run exists.
        if (
            not isinstance(run_id, str)
            or not run_id.strip()
            or not self.run_exists(run_id)
        ):
            raise ValueError("Run does not exist.")

        # Ensure metrics belong to the specified run.
        if not isinstance(metrics, dict) or metrics.get("run_id") != run_id:
            raise ValueError("Metrics do not belong to the specified run.")

        started = _utc_timestamp(metrics.get("started_at"))
        ended = _utc_timestamp(metrics.get("ended_at"))

        duration = _nonnegative(
            metrics.get("duration_seconds"),
            "duration_seconds"
        )

        cpu = _nonnegative(
            metrics.get("peak_cpu_percent"),
            "peak_cpu_percent"
        )

        memory = _nonnegative(
            metrics.get("peak_memory_mb"),
            "peak_memory_mb"
        )

        # Completion time and duration must both be present or absent.
        if (ended is None) != (duration is None):
            raise ValueError(
                "Completion time and duration must be provided together."
            )

        # Validate completed run timestamps and duration.
        if ended is not None:
            if started is None:
                raise ValueError("A completed run must have a start time.")

            seconds = (
                datetime.fromisoformat(ended)
                - datetime.fromisoformat(started)
            ).total_seconds()

            if seconds < 0 or not math.isclose(
                seconds,
                duration,
                abs_tol=0.001
            ):
                raise ValueError(
                    "Duration does not match the run timestamps."
                )

        # Store or update metrics for this run.
        with closing(sqlite3.connect(self.db_path)) as connection, connection:
            connection.execute("""
                INSERT INTO run_metrics (
                    run_id,
                    started_at,
                    ended_at,
                    duration_seconds,
                    peak_cpu_percent,
                    peak_memory_mb
                )
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(run_id) DO UPDATE SET
                    started_at = excluded.started_at,
                    ended_at = excluded.ended_at,
                    duration_seconds = excluded.duration_seconds,
                    peak_cpu_percent = excluded.peak_cpu_percent,
                    peak_memory_mb = excluded.peak_memory_mb
            """, (
                run_id,
                started,
                ended,
                duration,
                cpu,
                memory
            ))

    def get_metrics(self, run_id):
        """Retrieve stored timing and resource metrics using a run ID."""

        with closing(sqlite3.connect(self.db_path)) as connection:
            row = connection.execute("""
                SELECT
                    run_id,
                    started_at,
                    ended_at,
                    duration_seconds,
                    peak_cpu_percent,
                    peak_memory_mb
                FROM run_metrics
                WHERE run_id = ?
            """, (run_id,)).fetchone()

        if row is None:
            return None

        return {
            "run_id": row[0],
            "started_at": (
                datetime.fromisoformat(row[1]) if row[1] else None
            ),
            "ended_at": (
                datetime.fromisoformat(row[2]) if row[2] else None
            ),
            "duration_seconds": row[3],
            "peak_cpu_percent": row[4],
            "peak_memory_mb": row[5],
        }

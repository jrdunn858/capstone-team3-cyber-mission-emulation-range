from datetime import datetime, timezone


FINAL_STATUSES = {"passed", "failed", "killed", "error"}


def get_timestamp(value=None):
    """Return a UTC timestamp."""

    if value is None:
        return datetime.now(timezone.utc)

    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("Timestamp must include timezone information.")

    return value.astimezone(timezone.utc)


def record_run_start(run_id, runs, started_at=None):
    """Record when a pending test run begins."""

    if run_id not in runs:
        raise ValueError("Run does not exist.")

    run = runs[run_id]

    if run["status"] != "pending":
        raise ValueError("Run cannot be started.")

    start_time = get_timestamp(started_at)

    run["started_at"] = start_time
    run["ended_at"] = None
    run["duration_seconds"] = None
    run["status"] = "running"

    return run


def record_run_finish(run_id, runs, final_status, ended_at=None):
    """Record a confirmed run finish and calculate duration."""

    if run_id not in runs:
        raise ValueError("Run does not exist.")

    if final_status not in FINAL_STATUSES:
        raise ValueError("Run does not have a valid final status.")

    run = runs[run_id]

    if run["status"] != "running" or run["started_at"] is None:
        raise ValueError("Run has not started or has already finished.")

    start_time = get_timestamp(run["started_at"])
    end_time = get_timestamp(ended_at)

    if end_time < start_time:
        raise ValueError("Completion cannot occur before run start.")

    run["ended_at"] = end_time
    run["duration_seconds"] = (end_time - start_time).total_seconds()
    run["status"] = final_status

    return run
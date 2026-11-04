"""Example responses for the range endpoints, shown in /docs."""

RANGE_LEFT_BEHIND = {
    "range_id": "run-20261005-0007",
    "status": "stopped",
    "container_count": 1,
    "profile": "baseline",
    "run_id": "run-20261005-0007",
    "run_status": "failed",
    "flag": "Its run has finished (failed), but this environment still exists.",
}

RANGE_MANUAL = {
    "range_id": "range-001",
    "status": "stopped",
    "container_count": 2,
    "profile": "baseline",
    "run_id": None,
    "run_status": None,
    "flag": None,
}

RANGE_RUNNING = {
    "range_id": "run-20261005-0008",
    "status": "running",
    "container_count": 2,
    "profile": "baseline",
    "run_id": "run-20261005-0008",
    "run_status": "running",
    "flag": None,
}

RANGE_LIST = [RANGE_LEFT_BEHIND, RANGE_MANUAL, RANGE_RUNNING]

RANGE_DETAIL = {
    **RANGE_RUNNING,
    "created_at": "2026-10-05T14:09:40Z",
    "last_started_at": "2026-10-05T14:10:03Z",
    "last_stopped_at": None,
    "containers": [
        {"name": "ocmer-run-20261005-0008-linux-target-1", "status": "running"},
        {"name": "ocmer-run-20261005-0008-linux-target-2", "status": "running"},
    ],
    "network": {"name": "ocmer-run-20261005-0008-network", "exists": True},
    "cpu_percent": 12.5,
    "memory_mb": 410.0,
}

RANGE_NOT_FOUND = {"detail": "Range range-unknown not found"}

RANGES_UNAVAILABLE = {
    "detail": (
        "Docker couldn't be reached, so the ranges can't be shown. "
        "Check that Docker is running and that the backend has access to it, then try again."
    )
}

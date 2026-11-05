"""Range endpoints for the dashboard's System page (5.11.1).

These endpoints only read: they never change a range. Each range comes from the lifecycle (1.2) and is
matched to its run by ID, since a run's range has the run's ID as its range_id.

The handlers are plain functions, not async ones, because the lifecycle waits on Docker, so FastAPI
runs them in its thread pool. A RangeOperationError from the lifecycle means Docker couldn't be reached,
and the app answers 502 (the handler is in ocmer.api.app).
"""

from typing import Annotated, Any

import psycopg
from fastapi import APIRouter, Depends, HTTPException, status

from ocmer.api.deps import get_conn, get_lifecycle
from ocmer.api.schemas import range_examples, run_examples
from ocmer.api.schemas.common import ErrorResponse, example_response as _example
from ocmer.api.schemas.ranges import RangeDetail, RangeSummary
from ocmer.db.run_queries import get_run_statuses
from ocmer.db.runs import ACTIVE_STATUSES
from ocmer.services.range_lifecycle import DockerComposeRangeLifecycle, InvalidRangeError, RangeNotFoundError
from ocmer.services.resource_monitor import collect_resource_sample
from ocmer.services.run_keys import is_valid_run_key

DOCKER_UNAVAILABLE = _example(
    "Docker can't be reached, so the ranges can't be read.", range_examples.RANGES_UNAVAILABLE, ErrorResponse
)
DATABASE_UNAVAILABLE = _example(
    "The database can't be reached.", run_examples.DATABASE_UNAVAILABLE, ErrorResponse
)

router = APIRouter(
    prefix="/api/ranges",
    tags=["ranges"],
    responses={502: DOCKER_UNAVAILABLE, 503: DATABASE_UNAVAILABLE},
)


def _flag(range_id: str, range_status: str, run_status: str | None) -> str | None:
    """Why a range needs attention, or None.

    A running run needs its environment running, so anything else means it failed under the run. A
    pending run hasn't started, so its environment may not be up yet. Otherwise, a missing range has
    nothing left to clean up, so its status says enough, and a range with no run is only flagged if
    it's named like a run's, since any other range was made by hand.
    """
    if run_status == "running" and range_status != "running":
        return f"Its run is running, but this environment's status is {range_status}."
    if range_status == "missing":
        return None
    if run_status is None:
        return "Named like a run's environment, but no run has this ID." if is_valid_run_key(range_id) else None
    if run_status in ACTIVE_STATUSES:
        return None
    return f"Its run has finished ({run_status}), but this environment still exists."


def _summary_fields(report: dict[str, Any], container_count: int, run_status: str | None) -> dict[str, Any]:
    """A RangeSummary's fields, from the lifecycle's report on a range and its run's status."""
    range_id = report["range_id"]
    return {
        "range_id": range_id,
        "status": report["status"],
        "container_count": container_count,
        "profile": report["profile"],
        "run_id": range_id if run_status is not None else None,
        "run_status": run_status,
        "flag": _flag(range_id, report["status"], run_status),
    }


@router.get(
    "",
    response_model=list[RangeSummary],
    summary="List every range",
    responses={200: _example("Every range, with the ones that need attention first.", range_examples.RANGE_LIST)},
)
def list_ranges(
    lifecycle: Annotated[DockerComposeRangeLifecycle, Depends(get_lifecycle)],
    conn: Annotated[psycopg.Connection, Depends(get_conn)],
) -> list[RangeSummary]:
    """Every range and the run it belongs to: the ones that need attention first, then by ID (5.11.1).

    Returns an empty list when there are no ranges. Docker is asked first, so no database transaction
    is open while it answers.
    """
    reports = lifecycle.list()["ranges"]
    run_statuses = get_run_statuses(conn, [report["range_id"] for report in reports])
    ranges = [
        RangeSummary(**_summary_fields(report, report["containers"], run_statuses.get(report["range_id"])))
        for report in reports
    ]
    return sorted(ranges, key=lambda entry: (entry.flag is None, entry.range_id))


@router.get(
    "/{range_id}",
    response_model=RangeDetail,
    summary="Get one range",
    responses={
        200: _example("The range and its resources.", range_examples.RANGE_DETAIL),
        404: _example("No range has this ID.", range_examples.RANGE_NOT_FOUND, ErrorResponse),
    },
)
def get_range(
    range_id: str,
    lifecycle: Annotated[DockerComposeRangeLifecycle, Depends(get_lifecycle)],
    conn: Annotated[psycopg.Connection, Depends(get_conn)],
) -> RangeDetail:
    """One range with its containers, its network and, while it's running, its CPU and memory (5.11.1).

    A malformed ID gets the same 404 as an unknown one. If the range can't be measured, its CPU and
    memory are null and the answer is still 200.
    """
    try:
        report = lifecycle.status(range_id)
    except (InvalidRangeError, RangeNotFoundError):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=f"Range {range_id} not found") from None

    # Only a running range has anything to measure, and docker stats takes over a second.
    sample = collect_resource_sample(range_id, range_id, lifecycle) if report["status"] == "running" else None
    run_status = get_run_statuses(conn, [range_id]).get(range_id)
    return RangeDetail(
        **_summary_fields(report, len(report["containers"]), run_status),
        created_at=report["created_at"],
        last_started_at=report["last_started_at"],
        last_stopped_at=report["last_stopped_at"],
        containers=report["containers"],
        network=report["network"],
        cpu_percent=sample["cpu_percent"] if sample else None,
        memory_mb=sample["memory_mb"] if sample else None,
    )

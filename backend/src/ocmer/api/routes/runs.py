"""Dashboard run endpoints.

Task 5.1.1 defines the paths and schemas, and each endpoint names the task that built it.
"""

import logging
from collections.abc import Callable
from datetime import UTC
from typing import Annotated, Any

import psycopg
from fastapi import APIRouter, Body, Depends, HTTPException, status

from ocmer.api.deps import get_conn, get_tear_down
from ocmer.api.schemas import run_examples
from ocmer.api.schemas.common import ErrorResponse
from ocmer.api.schemas.runs import (
    AttackerEvent,
    KillRequest,
    KillResponse,
    RunDetail,
    RunSummary,
)
from ocmer.db.run_queries import get_run_detail, list_run_summaries, run_exists
from ocmer.db.runs import InvalidRunTransition, RunNotFound, claim_kill, finish_run, record_cleanup, release_kill
from ocmer.services.event_log import read_events
from ocmer.services.kill_switch import Cleanup, TeardownUnavailable

logger = logging.getLogger("uvicorn.error")


def _example(description: str, value: dict, model: type | None = None) -> dict[str, Any]:
    response: dict[str, Any] = {"description": description, "content": {"application/json": {"example": value}}}
    if model is not None:
        response["model"] = model
    return response


RUN_NOT_FOUND = _example("No run has this ID.", run_examples.RUN_NOT_FOUND, ErrorResponse)
DATABASE_UNAVAILABLE = _example(
    "The database can't be reached.", run_examples.DATABASE_UNAVAILABLE, ErrorResponse
)

# Every endpoint here reads or writes the database, so each can answer 503 (the handler is in app.py).
router = APIRouter(prefix="/api/runs", tags=["runs"], responses={503: DATABASE_UNAVAILABLE})


def _run_not_found(run_id: str) -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, detail=f"Run {run_id} not found")


@router.get(
    "",
    response_model=list[RunSummary],
    summary="List runs",
    responses={200: _example("Run summaries, newest first (by when each run was created).", run_examples.RUN_LIST)},
)
def list_runs(conn: Annotated[psycopg.Connection, Depends(get_conn)]) -> list[RunSummary]:
    """Return a summary of every run, newest first (5.2.1).

    Newest means most recently created, so a run that has not started yet is at the top. Returns an
    empty list when no runs exist.
    """
    return list_run_summaries(conn)


@router.get(
    "/{run_id}",
    response_model=RunDetail,
    summary="Get run detail",
    responses={
        200: _example("Run detail with test-case results.", run_examples.RUN_DETAIL),
        404: RUN_NOT_FOUND,
    },
)
def get_run(run_id: str, conn: Annotated[psycopg.Connection, Depends(get_conn)]) -> RunDetail:
    """Return one run with its measurements, cleanup result, kill record and test-case results (5.3.1)."""
    run = get_run_detail(conn, run_id)
    if run is None:
        raise _run_not_found(run_id)
    return run


@router.get(
    "/{run_id}/events",
    response_model=list[AttackerEvent],
    summary="List attacker events for a run",
    responses={
        200: _example("Attacker events, oldest first.", run_examples.RUN_EVENTS),
        404: RUN_NOT_FOUND,
    },
)
def list_run_events(run_id: str, conn: Annotated[psycopg.Connection, Depends(get_conn)]) -> list[AttackerEvent]:
    """Return the run's attacker events oldest first (5.3.2). Returns an empty list if the run has no log file.

    Events with the same timestamp are in the order they were logged.
    """
    # Checking the ID against the database first also means only a real run's file is ever read.
    if not run_exists(conn, run_id):
        raise _run_not_found(run_id)
    return read_events(run_id)


@router.post(
    "/{run_id}/kill",
    response_model=KillResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Kill an active run",
    responses={
        202: _example("The run is killed and its environment torn down.", run_examples.KILL_ACCEPTED),
        404: RUN_NOT_FOUND,
        409: _example("The run is not pending or running.", run_examples.RUN_NOT_ACTIVE, ErrorResponse),
        502: _example(
            "The run's environment couldn't be reached, so the run is still active.",
            run_examples.KILL_UNAVAILABLE,
            ErrorResponse,
        ),
    },
)
def kill_run(
    run_id: str,
    request: Annotated[KillRequest, Body(openapi_examples={"kill": {"value": run_examples.KILL_REQUEST}})],
    conn: Annotated[psycopg.Connection, Depends(get_conn)],
    tear_down: Annotated[Callable[[str], Cleanup], Depends(get_tear_down)],
) -> KillResponse:
    """Stop a pending or running run, tear its environment down and record who stopped it and why (5.4.1).

    Answers once the run is killed, normally within a few seconds. A second request while the first is
    still stopping the run gets the first one's kill record and doesn't tear down again. If the
    environment can't be reached, the run stays active and the answer is 502.
    """
    try:
        claim = claim_kill(conn, run_id, request.requested_by, request.reason)
    except RunNotFound:
        raise _run_not_found(run_id) from None
    except InvalidRunTransition as error:
        raise HTTPException(status.HTTP_409_CONFLICT, detail=str(error)) from None

    run_status = claim.status
    if claim.claimed:
        try:
            cleanup = tear_down(run_id)
        except Exception as error:
            # The run isn't recorded as killed, so it stays active and can be killed again.
            release_kill(conn, run_id, claim)
            if not isinstance(error, TeardownUnavailable):
                raise
            logger.error("Kill of run %s failed, the run is still active: %s", run_id, error)
            detail = run_examples.KILL_UNAVAILABLE["detail"]
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, detail=detail) from None
        with conn.transaction():
            finish_run(conn, run_id, "killed", killed_by=claim.killed_by, kill_reason=claim.kill_reason)
            record_cleanup(conn, run_id, cleanup.status, cleanup.error)
        run_status = "killed"
        logger.info(
            "Run %s killed by %s (%s); cleanup %s %s",
            run_id, claim.killed_by, claim.kill_reason, cleanup.status, cleanup.error or "",
        )

    return KillResponse(
        run_id=run_id,
        status=run_status,
        killed_by=claim.killed_by,
        killed_at=claim.killed_at.astimezone(UTC),
        kill_reason=claim.kill_reason,
    )

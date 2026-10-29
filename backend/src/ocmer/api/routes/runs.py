"""Dashboard run endpoints.

Task 5.1.1 defines the paths and schemas. Each handler returns 501 until its implementation
task lands (named in the handler); GET /api/runs (5.2.1), GET /api/runs/{run_id} (5.3.1) and
GET /api/runs/{run_id}/events (5.3.2) are built.
"""

from typing import Annotated, Any

import psycopg
from fastapi import APIRouter, Body, Depends, HTTPException, status

from ocmer.api.deps import get_conn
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
from ocmer.services.event_log import read_events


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


def _not_implemented(task: str) -> HTTPException:
    return HTTPException(status.HTTP_501_NOT_IMPLEMENTED, detail=f"Not implemented yet (task {task})")


def _run_not_found(run_id: str) -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, detail=f"Run {run_id} not found")


@router.get(
    "",
    response_model=list[RunSummary],
    summary="List runs",
    responses={200: _example("Run summaries, newest first (by when each run was created).", run_examples.RUN_LIST)},
)
def list_runs(conn: Annotated[psycopg.Connection, Depends(get_conn)]) -> list[RunSummary]:
    """Return a summary of every run, newest first.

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
    """Return one run with its measurements, cleanup result, kill record and test-case results."""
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
    """Return the run's attacker events oldest first. Returns an empty list if the run has no log file.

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
        202: _example("Kill accepted; the run stops within 10 seconds.", run_examples.KILL_ACCEPTED),
        404: RUN_NOT_FOUND,
        409: _example("The run is not pending or running.", run_examples.RUN_NOT_ACTIVE, ErrorResponse),
    },
)
def kill_run(
    run_id: str,
    request: Annotated[KillRequest, Body(openapi_examples={"kill": {"value": run_examples.KILL_REQUEST}})],
) -> KillResponse:
    """Ask the Testing Center to stop a pending or running run and record who stopped it and why.

    The request is accepted immediately; poll the run detail until its status is killed.
    """
    raise _not_implemented("5.4.1")

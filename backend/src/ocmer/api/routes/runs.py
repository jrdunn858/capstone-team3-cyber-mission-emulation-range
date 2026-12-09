"""Dashboard run endpoints.

Task 5.1.1 defines the paths and schemas, and each endpoint names the task that built it.
"""

import logging
from collections import Counter
from collections.abc import Callable
from datetime import UTC
from typing import Annotated

import psycopg
from fastapi import APIRouter, Body, Depends, HTTPException, status
from pydantic import ValidationError

from ocmer.api.deps import get_conn, get_tear_down
from ocmer.api.schemas import run_examples
from ocmer.api.schemas.common import ErrorResponse, example_response as _example
from ocmer.api.schemas.runs import (
    AttackerEvent,
    KillRequest,
    KillResponse,
    RunDetail,
    RunSummary,
)
from ocmer.db.run_queries import get_run_detail, list_run_summaries, run_exists
from ocmer.db.runs import InvalidRunTransition, KillClaim, RunNotFound, claim_kill, finish_kill, release_kill
from ocmer.services.event_log import read_events
from ocmer.services.environment_event_repository import get_run_environment_events
from ocmer.services.attack_footprint_correlation import (
    CorrelatedAttackFootprint,
    get_run_attack_footprint,
)
from ocmer.services.attack_footprint_repository import (
    StoredAttackFootprint, RunNotFinished, StoredFootprintNotFound, InvalidStoredFootprint,
    generate_and_store_attack_footprint, get_stored_attack_footprint,
)
from ocmer.services.environment_events import EnvironmentEvent
from ocmer.services.kill_switch import Cleanup, TeardownUnavailable

from ocmer.api.routes.ollama import generate_response
from ocmer.api.schemas.run_summary import PostRunSummary
from ocmer.services.run_reporting import build_summary_request, parse_summary

logger = logging.getLogger("uvicorn.error")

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

@router.post("/{run_id}/summary", response_model=PostRunSummary)
async def generate_run_summary(
    run_id: str,
    conn: Annotated[psycopg.Connection, Depends(get_conn)],
) -> PostRunSummary:
    run = get_run_detail(conn, run_id)
    if run is None:
        raise _run_not_found(run_id)

    record = run.model_dump(mode="json")
    if record["status"] not in {"passed", "failed", "killed", "error"}:
        raise HTTPException(
            status_code=409,
            detail="A summary is available only after the run ends.",
        )

    facts = {
        "status": record["status"],
        "duration_seconds": record["duration_seconds"],
        "test_case_counts": dict(
            Counter(case["result"] for case in record["test_cases"])
        ),
        "cleanup_status": record["cleanup_status"],
        "peak_cpu_percent": record["peak_cpu_percent"],
        "peak_memory_mb": record["peak_memory_mb"],
        "was_killed": record["killed_at"] is not None,
    }

    generated = await generate_response(build_summary_request(facts))
    try:
        return parse_summary(generated.response)
    except ValidationError as exc:
        raise HTTPException(
            status_code=502,
            detail="Ollama returned an invalid run summary.",
        ) from exc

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


@router.get(
    "/{run_id}/environment-events",
    response_model=list[EnvironmentEvent],
    summary="List environment observations for a run",
    responses={404: RUN_NOT_FOUND},
)
def list_run_environment_events(
    run_id: str, conn: Annotated[psycopg.Connection, Depends(get_conn)]
) -> list[EnvironmentEvent]:
    """Return stored environment observations for a real run (4.7.3).

    A run with no observations returns []; unknown runs return 404. Only
    events whose embedded run_id matches the requested run can be returned.
    """
    try:
        return get_run_environment_events(conn, run_id)
    except RunNotFound:
        raise _run_not_found(run_id) from None


@router.get(
    "/{run_id}/attack-footprint",
    response_model=CorrelatedAttackFootprint,
    summary="Correlate attacker actions with environment observations",
    responses={404: RUN_NOT_FOUND},
)
def get_attack_footprint(
    run_id: str, conn: Annotated[psycopg.Connection, Depends(get_conn)]
) -> CorrelatedAttackFootprint:
    """Return conservative, evidence-preserving correlations for an existing run (4.8.2).

    Only same-run events are eligible; unmatched events do not appear as links.
    Correlations are temporal/contextual candidates, NOT proven attack impact.
    """
    try:
        return get_run_attack_footprint(conn, run_id)
    except RunNotFound:
        raise _run_not_found(run_id) from None


@router.post(
    "/{run_id}/attack-footprint/generate",
    response_model=StoredAttackFootprint,
    summary="Generate and store an evidence-labeled attack footprint for a finished run",
    responses={
        404: RUN_NOT_FOUND,
        409: _example("The run hasn't ended yet.", run_examples.RUN_NOT_ENDED, ErrorResponse),
    },
)
def generate_attack_footprint(
    run_id: str, conn: Annotated[psycopg.Connection, Depends(get_conn)]
) -> StoredAttackFootprint:
    """Save a snapshot derived from existing source logs (4.8.3).

    A finished run with no attacker execution still gets a saved snapshot,
    explicitly marked incomplete. This endpoint also backfills older runs.
    """
    try:
        return generate_and_store_attack_footprint(conn, run_id)
    except (RunNotFound, ValueError) as error:
        if isinstance(error, RunNotFinished):
            raise HTTPException(status.HTTP_409_CONFLICT, detail=str(error)) from None
        if isinstance(error, RunNotFound):
            raise _run_not_found(run_id) from None
        raise


@router.get(
    "/{run_id}/attack-footprint/stored",
    response_model=StoredAttackFootprint,
    summary="Read the stored attack-footprint snapshot for a run",
    responses={
        404: _example(
            "No run has this ID, or the run has no saved footprint yet (a run from before footprints "
            "were saved, or a sample run). The detail says which.",
            run_examples.FOOTPRINT_NOT_SAVED,
            ErrorResponse,
        ),
        409: _example(
            "The saved footprint can't be read. Generating it again replaces it.",
            run_examples.FOOTPRINT_UNREADABLE,
            ErrorResponse,
        ),
    },
)
def read_stored_attack_footprint(
    run_id: str, conn: Annotated[psycopg.Connection, Depends(get_conn)]
) -> StoredAttackFootprint:
    """Read an existing snapshot; never calculate a missing one behind the scenes."""
    try:
        return get_stored_attack_footprint(conn, run_id)
    except RunNotFound:
        raise _run_not_found(run_id) from None
    except StoredFootprintNotFound as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=str(error)) from None
    except InvalidStoredFootprint as error:
        logger.warning("%s", error)
        detail = f"The attack footprint saved for run {run_id} can't be read; generate it again."
        raise HTTPException(status.HTTP_409_CONFLICT, detail=detail) from None


def _tear_down(
    conn: psycopg.Connection, run_id: str, claim: KillClaim, tear_down: Callable[[str], Cleanup]
) -> Cleanup:
    """Stop the run's environment. If that fails, the run isn't recorded as killed, so it can be killed again."""
    try:
        return tear_down(run_id)
    except Exception as error:
        release_kill(conn, run_id, claim)
        if not isinstance(error, TeardownUnavailable):
            raise
        logger.error("Kill of run %s failed, the run is still active: %s", run_id, error)
        detail = run_examples.KILL_UNAVAILABLE["detail"]
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, detail=detail) from None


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
    still stopping the run gets the first one's kill record and doesn't tear down again, and a request
    for a run that's already killed is answered 409 without touching its environment, so repeated
    kills never clean up twice (1.5.6). If the environment can't be reached, the run stays active and
    the answer is 502, within a minute.
    """
    try:
        record = claim_kill(conn, run_id, request.requested_by, request.reason)
        if record.claimed:
            cleanup = _tear_down(conn, run_id, record, tear_down)
            record = finish_kill(conn, run_id, record, cleanup.status, cleanup.error)
            logger.info(
                "Run %s killed by %s (%s); cleanup %s %s",
                run_id, record.killed_by, record.kill_reason, cleanup.status, cleanup.error or "",
            )
    except RunNotFound:
        raise _run_not_found(run_id) from None
    except InvalidRunTransition as error:
        raise HTTPException(status.HTTP_409_CONFLICT, detail=str(error)) from None

    return KillResponse(
        run_id=run_id,
        status=record.status,
        killed_by=record.killed_by,
        killed_at=record.killed_at.astimezone(UTC),
        kill_reason=record.kill_reason,
    )

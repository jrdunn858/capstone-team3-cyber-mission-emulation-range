"""Epic 4.5.3: API retrieval of a failed run and its environment context."""

from typing import Annotated

import psycopg
from fastapi import APIRouter, Depends, HTTPException, status

from ocmer.api.deps import get_conn
from ocmer.services.failure_reporting import (
    FailureCaseContext,
    FailureContextReport,
    FailureReportConflict,
    FailureReportIntegrityError,
    FailureRunNotFound,
    FailureTestNotFound,
    get_failure_case_context,
    get_failure_context,
)

router = APIRouter(prefix="/api/runs", tags=["evaluation"])


def _report_error(error: Exception) -> HTTPException:
    if isinstance(error, (FailureRunNotFound, FailureTestNotFound)):
        return HTTPException(status.HTTP_404_NOT_FOUND, detail=str(error))
    if isinstance(error, FailureReportConflict):
        return HTTPException(status.HTTP_409_CONFLICT, detail=str(error))
    # Never include a mismatched run's data or ID in an error response.
    return HTTPException(
        status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail="Run context could not be verified",
    )


@router.get(
    "/{run_id}/failure-context",
    response_model=FailureContextReport,
    summary="Get a failed run's test and environment context (4.5.3)",
    responses={404: {"description": "Unknown run"}, 409: {"description": "Run is not failed"}},
)
def read_failure_context(
    run_id: str,
    conn: Annotated[psycopg.Connection, Depends(get_conn)],
) -> FailureContextReport:
    try:
        return get_failure_context(conn, run_id)
    except (FailureRunNotFound, FailureReportConflict, FailureReportIntegrityError) as exc:
        raise _report_error(exc) from None


@router.get(
    "/{run_id}/failure-context/{test_case_id}",
    response_model=FailureCaseContext,
    summary="Get one failed test's run and environment context (4.5.3)",
    responses={404: {"description": "Unknown run or failed test"}, 409: {"description": "Run is not failed"}},
)
def read_failure_case_context(
    run_id: str,
    test_case_id: str,
    conn: Annotated[psycopg.Connection, Depends(get_conn)],
) -> FailureCaseContext:
    try:
        return get_failure_case_context(conn, run_id, test_case_id)
    except (
        FailureRunNotFound,
        FailureTestNotFound,
        FailureReportConflict,
        FailureReportIntegrityError,
    ) as exc:
        raise _report_error(exc) from None

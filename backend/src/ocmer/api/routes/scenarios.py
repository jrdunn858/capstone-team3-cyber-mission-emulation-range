"""Scenario endpoints (tickets 2.2.1, 5.5.1 and 5.11.3).

Exposes the shared scenario validator (``ocmer.services.scenario_validation``)
to the API (Epic 5) and AI planner (Epic 3) so scenarios and candidate
scenarios are checked against the shared schema before a run can start.

Saving a scenario and approving or rejecting its plan (5.5.1) use the same
validator. An invalid scenario gets a 422 that lists each problem and its field
(ScenarioInvalid; the handler is in ocmer.api.app). The System page counts saved
scenarios by approval status (5.11.3).
"""

import logging
from datetime import UTC
from typing import Annotated, Any

import psycopg
from fastapi import APIRouter, Body, Depends, HTTPException, status

from ocmer.api.deps import get_conn
from ocmer.api.schemas import run_examples, scenario_examples
from ocmer.api.schemas.common import ErrorResponse, example_response
from ocmer.api.schemas.saved_scenarios import (
    ApprovalCounts,
    ApproveRequest,
    PlanDecision,
    RejectRequest,
    SavedScenario,
    ScenarioInvalid,
)
from ocmer.api.schemas.scenarios import Scenario
from ocmer.db.approvals import PlanAlreadyDecided, PlanNotFound, count_plans_by_approval, decide_plan
from ocmer.db.scenarios import ScenarioAlreadyExists, UnknownTargetTemplate, save_scenario
from ocmer.services.scenario_validation import (
    ScenarioValidationError,
    ValidationIssue,
    validate_scenario,
)

logger = logging.getLogger("uvicorn.error")

router = APIRouter(prefix="/api/scenarios", tags=["scenarios"])

SCENARIO_INVALID = example_response(
    "The scenario isn't valid, so nothing was saved. Each problem is listed with its field.",
    scenario_examples.SCENARIO_INVALID,
    ScenarioInvalid,
)
SCENARIO_NOT_FOUND = example_response(
    "No saved scenario has this ID.", scenario_examples.SCENARIO_NOT_FOUND, ErrorResponse
)
DATABASE_UNAVAILABLE = example_response(
    "The database can't be reached.", run_examples.DATABASE_UNAVAILABLE, ErrorResponse
)

# POST /api/scenarios checks its body with the shared validator rather than FastAPI, so /docs is
# told the body's schema here.
SCENARIO_BODY = {
    "requestBody": {"content": {"application/json": {"schema": {"$ref": "#/components/schemas/Scenario"}}}}
}


def _invalid(path: str, message: str, error_type: str) -> ScenarioValidationError:
    """A single problem, answered the same way as the shared validator's (422 ScenarioInvalid)."""
    issue = ValidationIssue(path=path, message=message, error_type=error_type)
    return ScenarioValidationError(f"Scenario validation failed (1 error(s)): {path}: {message}", errors=[issue])


# Keep this above any future GET /{scenario_id}, or this path would be read as a scenario ID.
@router.get(
    "/approval-counts",
    response_model=ApprovalCounts,
    summary="Count saved scenarios by approval status",
    responses={
        200: example_response("How many saved scenarios have each status.", scenario_examples.APPROVAL_COUNTS),
        503: DATABASE_UNAVAILABLE,
    },
)
def get_approval_counts(conn: Annotated[psycopg.Connection, Depends(get_conn)]) -> ApprovalCounts:
    """How many saved scenarios are approved, waiting for approval and rejected, for the System page (5.11.3).

    A status no scenario has counts 0.
    """
    return ApprovalCounts(**count_plans_by_approval(conn))


@router.post(
    "/validate",
    response_model=Scenario,
    summary="Validate a scenario against the shared scenario schema",
    responses={422: SCENARIO_INVALID},
)
def validate_scenario_endpoint(
    payload: Any = Body(..., description="Scenario JSON object to validate."),
) -> Scenario:
    """Validate a scenario or AI-planner candidate scenario (task 2.2.1).

    Returns the validated scenario on success, or HTTP 422 listing each problem
    and its field (ScenarioInvalid) when the scenario violates the schema.
    """
    return validate_scenario(payload)


@router.post(
    "",
    response_model=SavedScenario,
    status_code=status.HTTP_201_CREATED,
    summary="Save a scenario",
    responses={
        201: example_response("The scenario is saved and approved.", scenario_examples.SAVED_SCENARIO),
        409: example_response(
            "A scenario with this scenario_id is already saved, or another scenario uses this scenario_name.",
            scenario_examples.SCENARIO_EXISTS,
            ErrorResponse,
        ),
        422: SCENARIO_INVALID,
        503: DATABASE_UNAVAILABLE,
    },
    openapi_extra=SCENARIO_BODY,
)
def save_scenario_endpoint(
    payload: Annotated[Any, Body(openapi_examples={"scenario": {"value": scenario_examples.SCENARIO}})],
    conn: Annotated[psycopg.Connection, Depends(get_conn)],
) -> SavedScenario:
    """Save a scenario a person wrote, so it can be run (5.5.1).

    The scenario is checked with the shared validator first, so an invalid one is never saved and
    gets a 422 listing each problem and its field. A scenario saved here is approved. AI-drafted
    scenarios are saved waiting for approval by the AI planner handoff (2.5.2) instead. This can't
    change a saved scenario, and two scenarios can't share a scenario_name, so both get a 409.
    """
    # Only a JSON object goes to the validator: it reads text as raw AI planner output.
    if not isinstance(payload, dict):
        raise _invalid("<root>", "Scenario must be a JSON object.", "model_type")
    scenario = validate_scenario(payload)
    try:
        save_scenario(conn, scenario)
    except UnknownTargetTemplate as error:
        raise _invalid("target_template", str(error), "unknown_target_template") from None
    except ScenarioAlreadyExists as error:
        raise HTTPException(status.HTTP_409_CONFLICT, detail=str(error)) from None
    logger.info("Scenario %s saved", scenario.scenario_id)
    return SavedScenario(
        scenario_id=scenario.scenario_id, scenario_name=scenario.scenario_name, approval_status="approved"
    )


def _decide(conn: psycopg.Connection, scenario_id: str, decision: str, request: ApproveRequest) -> PlanDecision:
    try:
        result = decide_plan(conn, scenario_id, decision, request.decided_by, request.reason)
    except PlanNotFound as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=str(error)) from None
    except PlanAlreadyDecided as error:
        raise HTTPException(status.HTTP_409_CONFLICT, detail=str(error)) from None
    if result.decided:
        logger.info("Scenario %s %s by %s (%s)", scenario_id, decision, result.decided_by, result.reason or "no note")
    return PlanDecision(
        scenario_id=scenario_id,
        approval_status=result.approval_status,
        decided_by=result.decided_by,
        decided_at=result.decided_at.astimezone(UTC) if result.decided_at is not None else None,
        reason=result.reason,
    )


@router.post(
    "/{scenario_id}/approve",
    response_model=PlanDecision,
    summary="Approve a scenario's plan",
    responses={
        200: example_response("The scenario is approved, so it can be run.", scenario_examples.PLAN_APPROVED),
        404: SCENARIO_NOT_FOUND,
        409: example_response("The scenario was rejected.", scenario_examples.ALREADY_REJECTED, ErrorResponse),
        503: DATABASE_UNAVAILABLE,
    },
)
def approve_scenario(
    scenario_id: str,
    conn: Annotated[psycopg.Connection, Depends(get_conn)],
    request: Annotated[
        ApproveRequest | None, Body(openapi_examples={"approve": {"value": scenario_examples.APPROVE_REQUEST}})
    ] = None,
) -> PlanDecision:
    """Approve a scenario that is waiting for approval, so it can be run (5.5.1).

    Records who approved it and when, with an optional note; the body can be left out. Approving it
    again returns the first approval. A rejected scenario can't be approved (409).
    """
    return _decide(conn, scenario_id, "approved", request or ApproveRequest())


@router.post(
    "/{scenario_id}/reject",
    response_model=PlanDecision,
    summary="Reject a scenario's plan",
    responses={
        200: example_response("The scenario is rejected, so it can never be run.", scenario_examples.PLAN_REJECTED),
        404: SCENARIO_NOT_FOUND,
        409: example_response("The scenario was approved.", scenario_examples.ALREADY_APPROVED, ErrorResponse),
        503: DATABASE_UNAVAILABLE,
    },
)
def reject_scenario(
    scenario_id: str,
    request: Annotated[RejectRequest, Body(openapi_examples={"reject": {"value": scenario_examples.REJECT_REQUEST}})],
    conn: Annotated[psycopg.Connection, Depends(get_conn)],
) -> PlanDecision:
    """Reject a scenario that is waiting for approval, so it can never be run (5.5.1).

    Records who rejected it, when and why; the reason is required. Rejecting it again returns the first
    rejection. An approved scenario can't be rejected (409).
    """
    return _decide(conn, scenario_id, "rejected", request)

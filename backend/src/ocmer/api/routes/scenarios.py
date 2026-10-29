"""Scenario validation endpoints (ticket 2.2.1).

Exposes the shared scenario validator (``ocmer.services.scenario_validation``)
to the API (Epic 5) and AI planner (Epic 3) so scenarios and candidate
scenarios are checked against the shared schema before a run can start.
"""

from typing import Any

from fastapi import APIRouter, Body, HTTPException, status

from ocmer.api.schemas.scenarios import Scenario
from ocmer.services.scenario_validation import (
    ScenarioValidationError,
    validate_scenario,
)

router = APIRouter(prefix="/api/scenarios", tags=["scenarios"])


@router.post(
    "/validate",
    response_model=Scenario,
    summary="Validate a scenario against the shared scenario schema",
)
def validate_scenario_endpoint(
    payload: Any = Body(..., description="Scenario JSON object to validate."),
) -> Scenario:
    """Validate a scenario or AI-planner candidate scenario (task 2.2.1).

    Returns the validated scenario on success, or HTTP 422 with structured
    validation errors when the scenario violates the schema.
    """
    try:
        return validate_scenario(payload)
    except ScenarioValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=exc.to_dict(),
        ) from exc


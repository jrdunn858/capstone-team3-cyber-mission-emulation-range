"""Scenario endpoints (tickets 2.2.1, 5.5.1, 5.5.2, 5.5.4, 5.5.5 and 5.11.3).

Exposes the shared scenario validator (``ocmer.services.scenario_validation``)
to the API (Epic 5) and AI planner (Epic 3) so scenarios and candidate
scenarios are checked against the shared schema before a run can start.

Saving a scenario and approving or rejecting its plan (5.5.1) use the same
validator. An invalid scenario gets a 422 that lists each problem and its field
(ScenarioInvalid; the handler is in ocmer.api.app). The dashboard's New scenario
form (5.5.2) is drawn from the format the validator checks against, which
GET /api/scenarios/schema serves with the allowed target templates listed, and
GET /api/scenarios/examples lists the example scenarios the form can start
from, with the goals the AI templates support. POST /api/scenarios/drafts has
the AI planner (Epic 3) draft a scenario for one of those goals and saves it
waiting for approval, for the form's Draft with AI box, or has the AI write the
test cases and steps for a goal in the operator's own words (3.7); either way the
draft's origin is saved with it, for its review page. Saved scenarios can be listed,
read and, until they're run, deleted (5.5.5). An approved one can be run (5.5.4):
its run is created here and carried out in the background by the run pipeline
(ocmer.services.run_pipeline). A run can be given another profile or number of
replicas than the scenario's (5.8.3), and one request can run a scenario with each
of several settings, one after another, to compare the runs (5.8.4). The System
page counts saved scenarios by approval status (5.11.3).
"""

import logging
import threading
from collections.abc import Callable
from datetime import UTC
from typing import Annotated, Any

import psycopg
from fastapi import APIRouter, Body, Depends, HTTPException, Query, Response, status
from fastapi.concurrency import run_in_threadpool

from ocmer.api.deps import get_conn, get_start_pipeline, get_start_pipelines_in_turn, get_try_scenario
from ocmer.api.routes.ollama import generate_scenario, write_scenario
from ocmer.api.schemas import run_examples, scenario_examples
from ocmer.api.schemas.ai_scenarios import ScenarioGenerateRequest
from ocmer.api.schemas.common import ErrorResponse, example_response
from ocmer.api.schemas.runs import RunSettings, RunsToCompare, RunsToCompareRequest, RunSummary, TestCaseResult
from ocmer.api.schemas.saved_scenarios import (
    ApprovalCounts,
    ApprovalStatus,
    ApproveRequest,
    DraftOriginInfo,
    DraftRequest,
    ExampleScenario,
    PlanDecision,
    RejectRequest,
    SavedDraft,
    SavedScenario,
    SavedScenarioDetail,
    ScenarioInvalid,
    ScenarioSummary,
    ScenarioTrial,
    StepFlag,
)
from ocmer.api.schemas.scenarios import Scenario
from ocmer.db import approvals
from ocmer.db.ai_drafts import DraftOrigin, get_draft_origin, record_draft_origin
from ocmer.db.approvals import PlanAlreadyDecided, PlanNotFound, count_plans_by_approval, decide_plan, get_plan_decision
from ocmer.db.run_queries import get_run_detail
from ocmer.db.runs import (
    InvalidRunTransition,
    PlanNotApproved,
    TestPlan,
    build_test_plan,
    describe_failure,
    finish_run,
)
from ocmer.db.scenarios import (
    ScenarioAlreadyExists,
    ScenarioHasRuns,
    UnknownTargetTemplate,
    delete_scenario,
    list_saved_scenarios,
    load_scenario,
    save_scenario,
)
from ocmer.services import target_types
from ocmer.services.example_scenarios import list_example_scenarios
from ocmer.services.scenario_generation import load_authoring_policy
from ocmer.services.scenario_rejection import log_scenario_rejection
from ocmer.services.scenario_trial import Trial, release_trial_lock, try_trial_lock
from ocmer.services.scenario_validation import (
    EPIC1_TEMPLATE_CATALOG,
    ScenarioValidationError,
    ValidationIssue,
    load_scenario_schema,
    review_flags,
    validate_candidate_scenario,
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

# Scenario IDs that name a page: the dashboard's /scenarios/new is the New scenario form, and
# GET /api/scenarios/schema, /approval-counts and /examples answer something else. A scenario saved
# under one could never be opened, so saving refuses them. The dashboard's router ignores case, so
# they're compared in lower case.
RESERVED_SCENARIO_IDS = frozenset({"new", "schema", "approval-counts", "examples"})

# The longest scenario_id and scenario_name the format allows (data/scenario.schema.json), so a draft's
# -2 or (2) still fits.
SCENARIO_ID_MAX_LENGTH = 93
SCENARIO_NAME_MAX_LENGTH = 150

# How many free ID and name pairs saving a draft tries, when another save takes the first ones meanwhile.
DRAFT_SAVE_TRIES = 5


def _invalid(path: str, message: str, error_type: str) -> ScenarioValidationError:
    """A single problem, answered the same way as the shared validator's (422 ScenarioInvalid)."""
    issue = ValidationIssue(path=path, message=message, error_type=error_type)
    return ScenarioValidationError(f"Scenario validation failed (1 error(s)): {path}: {message}", errors=[issue])


def _with_target_templates(schema: dict[str, Any]) -> dict[str, Any]:
    """The format as the New scenario form gets it: target_template lists the templates saving accepts.

    The format file names no templates. The shared validator checks target_template against Epic 1's
    template catalog (EPIC1_TEMPLATE_CATALOG), so the served format lists that catalog as the field's
    allowed values (enum), which the form draws as a dropdown. With only one template it's also the
    default, so the form starts with it chosen. load_scenario_schema reads the file afresh each time,
    so only this copy changes: the file, and what the validator checks against, stay as they are.
    """
    properties = schema.get("properties")
    field = properties.get("target_template") if isinstance(properties, dict) else None
    templates = sorted(EPIC1_TEMPLATE_CATALOG)
    if not isinstance(field, dict) or not templates:
        return schema
    field["enum"] = templates
    if len(templates) == 1:
        field["default"] = templates[0]
    return schema


def _as_plan_decision(result: approvals.PlanDecision) -> PlanDecision:
    """A plan's decision as the API answers it, with its time in UTC."""
    return PlanDecision(
        scenario_id=result.scenario_id,
        approval_status=result.approval_status,
        decided_by=result.decided_by,
        decided_at=result.decided_at.astimezone(UTC) if result.decided_at is not None else None,
        reason=result.reason,
    )


@router.get(
    "",
    response_model=list[ScenarioSummary],
    summary="List saved scenarios",
    responses={
        200: example_response("Every saved scenario, oldest first.", scenario_examples.SCENARIO_LIST),
        503: DATABASE_UNAVAILABLE,
    },
)
def list_scenarios_endpoint(
    conn: Annotated[psycopg.Connection, Depends(get_conn)],
    approval_status: Annotated[
        ApprovalStatus | None, Query(description="List only the scenarios with this approval status.")
    ] = None,
) -> list[ScenarioSummary]:
    """Every saved scenario, oldest first, with its target template, approval status and number of runs (5.5.5).

    The System page's counts open this list for one approval status (5.5.6).
    """
    return list_saved_scenarios(conn, approval_status.value if approval_status else None)


# Keep this above GET /{scenario_id}, or this path would be read as a scenario ID.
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


# Keep this above GET /{scenario_id} too, for the same reason.
@router.get(
    "/schema",
    response_model=dict[str, Any],
    summary="Get the scenario format",
    responses={
        200: example_response(
            "The scenario format: the JSON Schema (2020-12) that saving a scenario checks it against, "
            "with the target templates saving accepts listed under target_template.",
            scenario_examples.SCENARIO_SCHEMA,
        ),
        500: example_response(
            "The format's file is missing from the server or isn't valid JSON.",
            scenario_examples.SCHEMA_UNAVAILABLE,
            ErrorResponse,
        ),
    },
)
def get_scenario_schema() -> dict[str, Any]:
    """The scenario format, data/scenario.schema.json, with its target templates listed (5.5.2).

    It's the file the shared validator checks every scenario against, read on each request as the
    validator reads it, so the two always agree. The dashboard's New scenario form is drawn from it, so
    a field added to the format shows in the form. The file names no target templates, so
    target_template gets the ones saving accepts (Epic 1's catalog) as its allowed values, which the
    form shows as a dropdown. With only one, it's also the default.
    """
    try:
        schema = load_scenario_schema()
    except (OSError, ValueError) as error:
        logger.error("The scenario format can't be read: %s", error)
        raise HTTPException(
            status.HTTP_500_INTERNAL_SERVER_ERROR, detail="The scenario format on the server can't be read"
        ) from None
    if schema is None:
        logger.error("The scenario format is missing from the data folder")
        raise HTTPException(
            status.HTTP_500_INTERNAL_SERVER_ERROR, detail="The scenario format is missing from the server"
        )
    return _with_target_templates(schema)


# Keep this above GET /{scenario_id} too, for the same reason.
@router.get(
    "/examples",
    response_model=list[ExampleScenario],
    # A scenario never holds null (the format refuses it), so an unset description is left out and
    # each example is in the shape POST /api/scenarios takes.
    response_model_exclude_none=True,
    summary="List the example scenarios to start from",
    responses={
        200: example_response(
            "Every example that passes the scenario check: the example files, then the AI catalog's.",
            scenario_examples.EXAMPLE_SCENARIOS,
        ),
    },
)
def list_example_scenarios_endpoint() -> list[ExampleScenario]:
    """The example scenarios the New scenario form can start from (5.5.2).

    The example files in data/examples/valid/, by file name, then the scenarios in the AI planner's
    approved template catalog (data/ai/approved-templates.json), in its order. Each is checked with the
    shared validator first; one that can't be read or doesn't pass is left out, and the server log says
    why, so the form is never offered a scenario saving would refuse. Read on each request, so a new
    example shows at once. Needs no database.
    """
    return list_example_scenarios()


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
    payload: Annotated[
        Any,
        Body(
            openapi_examples={
                "scenario": {"value": scenario_examples.SCENARIO},
                "with_steps": {
                    "summary": "With steps, a profile and replicas",
                    "value": scenario_examples.SCENARIO_WITH_STEPS,
                },
            }
        ),
    ],
    conn: Annotated[psycopg.Connection, Depends(get_conn)],
) -> SavedScenario:
    """Save a scenario a person wrote, so it can be run (5.5.1).

    The scenario is checked with the shared validator first, so an invalid one is never saved and
    gets a 422 listing each problem and its field. A scenario saved here is approved. AI-drafted
    scenarios are saved waiting for approval by the AI planner handoff (2.5.2) instead. This can't
    change a saved scenario, and two scenarios can't share a scenario_name, so both get a 409. The
    IDs new, schema, approval-counts and examples name pages, so they get a 422.
    """
    # Only a JSON object goes to the validator: it reads text as raw AI planner output.
    if not isinstance(payload, dict):
        raise _invalid("<root>", "Scenario must be a JSON object.", "model_type")
    scenario = validate_scenario(payload)
    if scenario.scenario_id.lower() in RESERVED_SCENARIO_IDS:
        raise _invalid(
            "scenario_id",
            f"{scenario.scenario_id!r} is the name of a page, so a scenario with this ID couldn't be opened. "
            "Choose another ID.",
            "reserved_scenario_id",
        )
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


def _first_free(value: str, taken: Callable[[str], bool], suffix: Callable[[int], str], max_length: int) -> str:
    """value if it isn't taken, or else value with the first free suffix, shortened so it fits max_length."""
    if not taken(value):
        return value
    number = 2
    while True:
        ending = suffix(number)
        candidate = value[: max_length - len(ending)] + ending
        if not taken(candidate):
            return candidate
        number += 1


def _save_draft(conn: psycopg.Connection, draft: Scenario, origin: DraftOrigin) -> Scenario:
    """Save an AI draft waiting for approval, under an ID and a name no saved scenario has (5.5.2).

    The AI often keeps its template's ID and name, which an earlier draft, or the template saved from
    the examples, may already have. A draft never replaces a saved scenario (save_scenario's
    update_existing stays False), so it gets the first free ID with -2, -3... added and a name with
    (2), (3)... added instead. If another save takes them first, the next free ones are tried. Where
    it came from is recorded with it, in the same transaction, so a draft is never saved without it (3.7).

    Reading the saved IDs and names is inside the transaction block too. A query before the block
    would open the connection's transaction and leave the block a savepoint inside it, and the draft
    would then only be committed when the request's connection closes, after the answer has gone
    out: the review page the dashboard opens next would find no such scenario.
    """
    for _ in range(DRAFT_SAVE_TRIES):
        try:
            with conn.transaction():
                saved = list_saved_scenarios(conn)
                ids = {summary.scenario_id for summary in saved}
                names = {summary.scenario_name for summary in saved}
                free = draft.model_copy(
                    update={
                        "scenario_id": _first_free(
                            draft.scenario_id,
                            lambda value: value in ids or value.lower() in RESERVED_SCENARIO_IDS,
                            lambda number: f"-{number}",
                            SCENARIO_ID_MAX_LENGTH,
                        ),
                        "scenario_name": _first_free(
                            draft.scenario_name,
                            names.__contains__,
                            lambda number: f" ({number})",
                            SCENARIO_NAME_MAX_LENGTH,
                        ),
                    }
                )
                save_scenario(conn, free, approval_status=ApprovalStatus.PENDING_APPROVAL.value)
                record_draft_origin(conn, free.scenario_id, origin)
        except ScenarioAlreadyExists:
            continue
        return free
    raise HTTPException(
        status.HTTP_409_CONFLICT,
        detail="Other scenarios kept taking the draft's ID and name, so it wasn't saved. Try again.",
    )


@router.post(
    "/drafts",
    response_model=SavedDraft,
    status_code=status.HTTP_201_CREATED,
    summary="Draft a scenario with AI and save it for review",
    responses={
        201: example_response(
            "The draft is saved, waiting for a person to approve or reject it on its review page.",
            scenario_examples.SAVED_DRAFT,
        ),
        422: example_response(
            "The goal is missing, blank or over 1,000 characters; the AI planner has no template for it; or, "
            "when the AI writes the draft, it says the target can't check the goal. Nothing was saved.",
            scenario_examples.DRAFT_UNSUPPORTED_GOAL,
            ErrorResponse,
        ),
        500: example_response(
            "The AI's authoring policy (data/ai/authoring-policy.json) or an example it names can't be loaded. "
            "Nothing was saved.",
            scenario_examples.DRAFT_POLICY_UNAVAILABLE,
            ErrorResponse,
        ),
        502: example_response(
            "The AI's answer couldn't be used as a scenario, or a draft it wrote breaks the authoring policy. "
            "Nothing was saved. Trying again often works.",
            scenario_examples.DRAFT_UNUSABLE,
            ErrorResponse,
        ),
        503: example_response(
            "Ollama or the database can't be reached. Nothing was saved.",
            scenario_examples.DRAFT_AI_UNREACHABLE,
            ErrorResponse,
        ),
        504: example_response(
            "Ollama took too long to answer. Nothing was saved.", scenario_examples.DRAFT_TIMEOUT, ErrorResponse
        ),
    },
)
async def draft_scenario_endpoint(
    request: Annotated[
        DraftRequest,
        Body(
            openapi_examples={
                "goal": {"summary": "From a template", "value": scenario_examples.DRAFT_REQUEST},
                "write": {"summary": "Written by the AI", "value": scenario_examples.DRAFT_WRITE_REQUEST},
            }
        ),
    ],
    conn: Annotated[psycopg.Connection, Depends(get_conn)],
) -> SavedDraft:
    """Draft a scenario for a goal with AI and save it waiting for approval (5.5.2, 3.7).

    The New scenario form's Draft with AI box drafts in one of two ways:

    - mode "template", the default: the goal is one of the AI templates' supported goals, which
      GET /api/scenarios/examples lists. The AI planner (POST /api/ollama/scenario, Epic 3) picks a
      template and copies its test cases, and its errors are answered as they are.
    - mode "write": the goal is in the operator's own words, and the AI writes the test cases and
      their steps itself, within the authoring policy (ocmer.api.routes.ollama.write_scenario). It
      answers 422 with the AI's reason when it says the target can't check the goal, and 502 when a
      draft breaks the policy.

    The draft is checked with the shared validator, then saved waiting for approval: it can't be run
    until a person approves it on its review page, and the form's own save, which approves, isn't used.
    It never replaces a saved scenario: when its ID or name is taken, -2 or (2) and so on is added.
    How it was drafted, the goal and the model are saved with it, for the review page.
    """
    if request.mode == "write":
        written = await write_scenario(request.goal)
        draft, model, template_id = written.scenario, written.model, None
    else:
        drafted = await generate_scenario(ScenarioGenerateRequest(goal=request.goal))
        try:
            draft = validate_candidate_scenario(drafted.candidate)
        except ScenarioValidationError as error:
            candidate_id = drafted.candidate.get("scenario_id")
            log_scenario_rejection(
                source="POST /api/scenarios/drafts",
                scenario_id=candidate_id if isinstance(candidate_id, str) else None,
                template_id=drafted.template_id,
                reason=str(error),
                errors=error.errors,
            )
            raise HTTPException(
                status.HTTP_502_BAD_GATEWAY,
                detail=f"The AI's draft isn't a valid scenario, so nothing was saved. {error}",
            ) from None
        model, template_id = drafted.model, drafted.template_id
    origin = DraftOrigin(mode=request.mode, goal=request.goal, model=model, template_id=template_id)
    try:
        saved = await run_in_threadpool(_save_draft, conn, draft, origin)
    except UnknownTargetTemplate as error:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY,
            detail=f"The AI's draft uses a target template this server doesn't have, so nothing was saved. {error}",
        ) from None
    logger.info(
        "AI draft %s saved waiting for approval (mode %s, goal %r, template %s, model %s)",
        saved.scenario_id,
        request.mode,
        request.goal,
        template_id,
        model,
    )
    return SavedDraft(
        scenario_id=saved.scenario_id,
        scenario_name=saved.scenario_name,
        approval_status=ApprovalStatus.PENDING_APPROVAL,
        mode=request.mode,
        template_id=template_id,
        model=model,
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
    return _as_plan_decision(result)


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


@router.post(
    "/{scenario_id}/trial",
    response_model=ScenarioTrial,
    summary="Try a draft on a temporary range",
    responses={
        200: example_response(
            "How each test case turned out. The temporary range is removed again, and nothing is saved.",
            scenario_examples.SCENARIO_TRIAL,
        ),
        404: SCENARIO_NOT_FOUND,
        409: example_response(
            "The scenario isn't waiting for approval, or another draft is being tried.",
            scenario_examples.TRIAL_BUSY,
            ErrorResponse,
        ),
        503: DATABASE_UNAVAILABLE,
    },
)
def try_scenario_endpoint(
    scenario_id: str,
    conn: Annotated[psycopg.Connection, Depends(get_conn)],
    try_draft: Annotated[Callable[[Scenario], Trial], Depends(get_try_scenario)],
) -> ScenarioTrial:
    """Run a draft's test cases once on a temporary range, so its reviewer sees how they turn out (3.7).

    Only a scenario waiting for approval can be tried: its review page's Try it asks for this, after a
    person has read its commands. The range has the draft's settings and is removed again afterwards,
    and nothing is saved: no run record, no results, no change to the approval. A trial can take a
    couple of minutes; test cases still to start when its time runs out are reported as not run. One
    draft is tried at a time, on every backend sharing this database, so another trial gets a 409. If
    the range can't be started, the answer says why, with every test case not run.
    """
    decision, scenario = _saved_scenario(conn, scenario_id)
    if decision.approval_status != ApprovalStatus.PENDING_APPROVAL.value:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail=f"Scenario {scenario_id} is {decision.approval_status}; only a draft waiting for approval can be tried",
        )
    if not try_trial_lock(conn):
        raise HTTPException(
            status.HTTP_409_CONFLICT, detail="Another draft is being tried. Try again when it's finished."
        )
    try:
        trial = try_draft(scenario)
    finally:
        release_trial_lock(conn)
    logger.info("Draft %s tried on %s: passed=%s, cleanup %s", scenario_id, trial.range_id, trial.passed, trial.cleanup.status)
    return ScenarioTrial(
        scenario_id=scenario_id,
        range_id=trial.range_id,
        passed=trial.passed,
        test_cases=[
            TestCaseResult(
                test_case_id=result.test_case_id,
                action=result.action,
                expected_outcome=result.expected_outcome,
                actual_outcome=result.actual_outcome,
                result=result.result,
                duration_seconds=result.duration_seconds,
                # Each step's result, as a run's page shows them (2.6.4).
                steps=None if result.steps is None else [step.as_saved() for step in result.steps],
            )
            for result in trial.results
        ],
        error=trial.error,
        cleanup_status=trial.cleanup.status,
        cleanup_error=trial.cleanup.error,
    )


@router.get(
    "/{scenario_id}",
    response_model=SavedScenarioDetail,
    summary="Get a saved scenario and its approval decision",
    responses={
        200: {
            "description": "The scenario as saved, its approval decision, and where it came from when AI drafted it.",
            "content": {
                "application/json": {
                    "examples": {
                        "written_by_a_person": {"value": scenario_examples.SCENARIO_DETAIL},
                        "written_by_the_ai": {
                            "summary": "A draft the AI wrote, waiting for review (3.7)",
                            "value": scenario_examples.WRITTEN_DRAFT_DETAIL,
                        },
                    }
                }
            },
        },
        404: SCENARIO_NOT_FOUND,
        503: DATABASE_UNAVAILABLE,
    },
)
def get_scenario(scenario_id: str, conn: Annotated[psycopg.Connection, Depends(get_conn)]) -> SavedScenarioDetail:
    """A saved scenario's environment settings, test cases and approval decision (5.5.5).

    The scenario is looked up by its scenario_id, never by its name. A draft Draft with AI made also
    says how it was drafted, for what goal and by which model, and one the AI wrote what a reviewer
    should look at in its steps (3.7).
    """
    decision, scenario = _saved_scenario(conn, scenario_id)
    return SavedScenarioDetail(
        scenario=scenario, approval=_as_plan_decision(decision), ai=_draft_info(get_draft_origin(conn, scenario_id), scenario)
    )


def _saved_scenario(conn: psycopg.Connection, scenario_id: str) -> tuple[approvals.PlanDecision, Scenario]:
    """A saved scenario and its approval decision, by its scenario_id, or a 404 when no scenario has that ID.

    A saved scenario that no longer passes the scenario check is a 500.
    """
    decision = get_plan_decision(conn, scenario_id)
    try:
        # load_scenario also matches a name, but an exact ID always comes first, so once the ID is
        # known to exist it returns that scenario. The ID check after it covers a delete in between.
        scenario = load_scenario(conn, scenario_id) if decision is not None else None
    except ScenarioValidationError as error:
        # A saved scenario that no longer passes the check is the server's problem, not the request's,
        # so it gets a 500 rather than the 422 an invalid submitted scenario gets.
        logger.error("Saved scenario %s no longer passes the scenario check: %s", scenario_id, error)
        raise HTTPException(
            status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"Saved scenario {scenario_id} no longer passes the scenario check"
        ) from None
    if decision is None or scenario is None or scenario.scenario_id != scenario_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=f"Scenario {scenario_id} not found")
    return decision, scenario


def _draft_info(origin: DraftOrigin | None, scenario: Scenario) -> DraftOriginInfo | None:
    """Where a draft came from, as its page shows it: for one the AI wrote, with what to look at in each step (3.7).

    The flags are worked out each time the draft is read, so a change to their rules, or to the
    authoring policy they're checked against, applies to drafts already saved. If the policy can't be
    loaded, the flags that need it are left out, and the server log says why.
    """
    if origin is None:
        return None
    flags = []
    if origin.mode == "write":
        try:
            policy = load_authoring_policy()
        except (OSError, ValueError) as error:
            logger.warning("Review flags for %s worked out without the authoring policy: %s", scenario.scenario_id, error)
            policy = None
        flags = [
            StepFlag(test_case_id=flag.test_case_id, step=flag.step, kind=flag.kind, message=flag.message)
            for flag in review_flags(scenario, policy)
        ]
    return DraftOriginInfo(
        mode=origin.mode, goal=origin.goal, model=origin.model, template_id=origin.template_id, flags=flags
    )


@router.delete(
    "/{scenario_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a saved scenario that has never been run",
    responses={
        204: {"description": "The scenario, its test cases and its configuration are deleted."},
        404: SCENARIO_NOT_FOUND,
        409: example_response(
            "The scenario has runs, so nothing was deleted.", scenario_examples.SCENARIO_HAS_RUNS, ErrorResponse
        ),
        503: DATABASE_UNAVAILABLE,
    },
)
def delete_scenario_endpoint(scenario_id: str, conn: Annotated[psycopg.Connection, Depends(get_conn)]) -> Response:
    """Delete a saved scenario that has never been run, whatever its approval status (5.5.5).

    A rejected draft's scenario_id can then be saved again. A scenario with runs can't be deleted
    (409), so every run keeps the scenario it ran.
    """
    try:
        delete_scenario(conn, scenario_id)
    except PlanNotFound as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=str(error)) from None
    except ScenarioHasRuns as error:
        raise HTTPException(status.HTTP_409_CONFLICT, detail=str(error)) from None
    logger.info("Scenario %s deleted", scenario_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _new_run(conn: psycopg.Connection, scenario_id: str, settings: RunSettings | None = None) -> TestPlan:
    """Create a pending run for an approved scenario, or answer why it can't be run.

    The run starts with the scenario's own target template, profile and replicas, or with the ones
    settings gives (5.8.3), which build_test_plan (2.3.3) puts in their place and saves on the run:
    the profile and replicas in its environment_config (4.5.1), the template as its own (1.8.1).
    """
    # build_test_plan also matches a scenario's name, so the ID is checked first.
    if get_plan_decision(conn, scenario_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=f"Scenario {scenario_id} not found")
    try:
        return build_test_plan(
            conn,
            scenario_id,
            profile=settings.profile if settings else None,
            replicas=settings.replicas if settings else None,
            target_template=settings.target_template if settings else None,
        )
    except PlanNotFound as error:  # deleted since the check above
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=str(error)) from None
    except PlanNotApproved as error:
        raise HTTPException(status.HTTP_409_CONFLICT, detail=str(error)) from None
    except ScenarioValidationError as error:
        # As for a read (5.5.5): a saved scenario that no longer passes the check is the server's
        # problem, so it gets a 500, and it isn't logged as a rejected submission.
        logger.error("Saved scenario %s no longer passes the scenario check: %s", scenario_id, error)
        raise HTTPException(
            status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"Saved scenario {scenario_id} no longer passes the scenario check"
        ) from None
    except ValueError as error:
        # The scenario's own settings can't be used, for example a replicas value that isn't a number.
        raise HTTPException(
            status.HTTP_409_CONFLICT, detail=f"Scenario {scenario_id} can't be run with its settings: {error}"
        ) from None


@router.post(
    "/{scenario_id}/runs",
    response_model=RunSummary,
    status_code=status.HTTP_201_CREATED,
    summary="Run an approved scenario",
    responses={
        201: example_response("The run is created and is being carried out.", run_examples.RUN_SUMMARY_PENDING),
        404: SCENARIO_NOT_FOUND,
        409: example_response(
            "The scenario is waiting for approval or rejected, or its settings can't be used, so no run was created.",
            scenario_examples.SCENARIO_NOT_APPROVED,
            ErrorResponse,
        ),
        503: DATABASE_UNAVAILABLE,
    },
)
def run_scenario_endpoint(
    scenario_id: str,
    conn: Annotated[psycopg.Connection, Depends(get_conn)],
    start: Annotated[Callable[[TestPlan], threading.Thread], Depends(get_start_pipeline)],
    settings: Annotated[
        RunSettings | None,
        Body(
            openapi_examples={
                "lab": {"summary": "On the lab profile, with two targets", "value": run_examples.RUN_SETTINGS},
                "target_type": {
                    "summary": "On another target type, with an SSH server",
                    "value": run_examples.RUN_SETTINGS_TARGET_TYPE,
                },
            }
        ),
    ] = None,
) -> RunSummary:
    """Start a run of an approved scenario and answer with the new run, which is pending (5.5.4).

    The run pipeline (5.14.1) carries the run out in the background: it creates and starts the run's
    environment, finishes the run and removes the environment. The answer doesn't wait for any of
    that, so read the run (GET /api/runs/{run_id}) to follow it. If the environment can't be created
    or started, the run ends as error and says why.

    With no body, the run uses the scenario's own settings. A body can give another target template
    (1.8.1), profile or number of replicas for this run (5.8.3); the run's target_template and
    environment_config show what it ran with. A target template that isn't in the target type catalog
    gets 422, naming the ones that are.

    The scenario is looked up by its scenario_id, never by its name. One that is waiting for approval
    or rejected can't be run (409), and nothing is created.
    """
    # One transaction, and the first thing this request does with its connection, so the run is
    # saved when the block ends. The pipeline looks for the run on a connection of its own.
    with conn.transaction():
        test_plan = _new_run(conn, scenario_id, settings)
        run = get_run_detail(conn, test_plan.run_key)

    try:
        start(test_plan)
    except Exception as error:
        # Nothing will carry the run out now, so it mustn't be left pending.
        logger.exception("Run %s of scenario %s couldn't be started", test_plan.run_key, scenario_id)
        try:
            finish_run(
                conn, test_plan.run_key, "error", error_reason=describe_failure("The run couldn't be started", error)
            )
        except InvalidRunTransition:
            pass  # an operator has already killed it
        raise HTTPException(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Run {test_plan.run_key} couldn't be started, so it was ended as error",
        ) from None
    logger.info("Run %s started for scenario %s", test_plan.run_key, scenario_id)
    return run


@router.post(
    "/{scenario_id}/runs/compare",
    response_model=RunsToCompare,
    status_code=status.HTTP_201_CREATED,
    summary="Run an approved scenario with each of several settings, to compare them",
    responses={
        201: example_response(
            "A run is created for each of the settings, and they're carried out one after another.",
            run_examples.RUNS_TO_COMPARE,
        ),
        404: SCENARIO_NOT_FOUND,
        409: example_response(
            "The scenario is waiting for approval or rejected, or its settings can't be used, so no run was created.",
            scenario_examples.SCENARIO_NOT_APPROVED,
            ErrorResponse,
        ),
        422: example_response(
            "Fewer than 2 or more than 4 settings, or two that give the same environment, so no run was created.",
            run_examples.SAME_ENVIRONMENT_TWICE,
            ErrorResponse,
        ),
        503: DATABASE_UNAVAILABLE,
    },
)
def run_to_compare_endpoint(
    scenario_id: str,
    request: Annotated[
        RunsToCompareRequest,
        Body(
            openapi_examples={
                "profiles": {"summary": "Baseline and lab", "value": run_examples.RUNS_TO_COMPARE_REQUEST},
                "target_types": {
                    "summary": "On linux-basic and on linux-ssh",
                    "value": run_examples.RUNS_TO_COMPARE_TARGET_TYPES,
                },
            }
        ),
    ],
    conn: Annotated[psycopg.Connection, Depends(get_conn)],
    start_in_turn: Annotated[Callable[[list[TestPlan]], threading.Thread], Depends(get_start_pipelines_in_turn)],
) -> RunsToCompare:
    """Run an approved scenario once with each of these settings, one after another (5.8.4).

    Each settings is as for one run (POST /api/scenarios/{scenario_id}/runs, 5.8.3). Every run is
    created now, pending, in the order given, and the run pipeline carries them out one at a time in
    the background, so only one of them has an environment at a time. A run that's killed or stopped
    before its turn is skipped, and the rest still run. Compare them on the dashboard's comparison
    page (5.8.1), or read each one (GET /api/runs/{run_id}).

    Every run has the run time limit from when it's created, so the last of them waits for the others
    within it. Either every run is created or none is: an unknown scenario (404), one that can't be run
    (409), or settings that repeat an environment (422) create nothing. Two settings give the same
    environment when, once the scenario's own fill in what they leave out, they have the same target
    template, profile configuration (default is baseline) and replicas.
    """
    with conn.transaction():
        test_plans = [_new_run(conn, scenario_id, settings) for settings in request.settings]
        _refuse_the_same_environment_twice(test_plans)
        runs = [get_run_detail(conn, test_plan.run_key) for test_plan in test_plans]

    try:
        start_in_turn(test_plans)
    except Exception as error:
        # Nothing will carry the runs out now, so they mustn't be left pending.
        logger.exception("The runs of scenario %s to compare couldn't be started", scenario_id)
        for test_plan in test_plans:
            try:
                finish_run(
                    conn,
                    test_plan.run_key,
                    "error",
                    error_reason=describe_failure("The run couldn't be started", error),
                )
            except InvalidRunTransition:
                pass  # an operator has already killed it
        raise HTTPException(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="The runs couldn't be started, so they were ended as error",
        ) from None
    logger.info(
        "Runs %s started for scenario %s, to compare",
        ", ".join(test_plan.run_key for test_plan in test_plans),
        scenario_id,
    )
    return RunsToCompare(runs=runs)


def _refuse_the_same_environment_twice(test_plans: list[TestPlan]) -> None:
    """Answer 422 when two runs would start the same environment: the same target template, profile
    configuration and replicas.

    A profile's configuration is its folder for the run's target type (1.8.1). baseline and default
    share one folder for each type, so they're the same here, and one profile on two types isn't.
    """
    seen: dict[tuple[str, str, int], int] = {}
    for number, test_plan in enumerate(test_plans, start=1):
        target = target_types.TARGET_TYPES.get(test_plan.target_template)
        folder = target.profiles.get(test_plan.profile, test_plan.profile) if target else test_plan.profile
        environment = (test_plan.target_template, folder, test_plan.replicas)
        if environment in seen:
            targets = "target" if test_plan.replicas == 1 else "targets"
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=(
                    f"Settings {seen[environment]} and {number} give the same environment "
                    f"({test_plan.target_template}, the {test_plan.profile} profile with {test_plan.replicas} "
                    f"{targets}), so nothing was run. Choose settings that differ."
                ),
            )
        seen[environment] = number

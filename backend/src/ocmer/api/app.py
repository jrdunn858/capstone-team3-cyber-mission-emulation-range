import asyncio
import logging
import threading
from contextlib import asynccontextmanager, suppress

import psycopg
from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse


from ocmer.api.routes import failure_reporting, ollama, ranges, runs, scenarios
from ocmer.api.schemas import range_examples
from ocmer.api.schemas.saved_scenarios import FieldError, ScenarioInvalid
from ocmer.config import settings
from ocmer.db.setup import prepare_database
from ocmer.services import scenario_trial, stuck_runs
from ocmer.services.range_lifecycle import RangeOperationError

from ocmer.services.scenario_rejection import log_scenario_rejection
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from ocmer.services.scenario_validation import (
    ScenarioValidationError,
    ValidationIssue,
)

logger = logging.getLogger("uvicorn.error")


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Runs once when the server starts, before it accepts any requests. On an empty
    # database this creates every table. If PostgreSQL can't be reached, the app
    # stops here with the error instead of starting and failing on every request.
    watcher = None
    if settings.migrate_on_startup:
        created, applied = await run_in_threadpool(prepare_database, settings.database_url)
        if created:
            logger.info("Created the database")
        logger.info("Database migrations applied: %s", ", ".join(applied) if applied else "none, already up to date")
        await _stop_runs_left_behind()
        _start_removing_trials_left_behind()
        # Stops runs past their time limit while the server is up (5.14.4).
        watcher = asyncio.create_task(stuck_runs.watch_for_stuck_runs())
    try:
        yield
    finally:
        if watcher is not None:
            watcher.cancel()
            with suppress(asyncio.CancelledError):
                await watcher


async def _stop_runs_left_behind() -> None:
    """End the runs nothing is carrying out any more as error, and remove their environments (5.14.4).

    The runs the server was carrying out when it last stopped are among them. This never keeps the
    server from starting: a failure is logged, and those runs are still stopped at their time limit.
    """
    try:
        stopped = await run_in_threadpool(stuck_runs.on_own_connection, stuck_runs.stop_runs_left_behind)
    except Exception:
        logger.exception("Couldn't stop the runs nothing was carrying out any more")
        return
    if stopped:
        logger.info("Stopped runs nothing was carrying out any more: %s", ", ".join(stopped))


def _start_removing_trials_left_behind() -> None:
    """Remove the trial ranges a stopped server left behind (3.7), in the background.

    Listing the ranges takes a few Docker calls for each, so the server doesn't wait for it.
    """
    threading.Thread(target=_remove_trials_left_behind, name="remove-trials-left-behind", daemon=True).start()


def _remove_trials_left_behind() -> None:
    """Remove the temporary ranges of drafts' trials a stopped server left behind (3.7).

    Never keeps the server from starting, and never touches a trial that's running: a failure is
    logged, and the ranges are tried again next time.
    """
    try:
        removed = stuck_runs.on_own_connection(scenario_trial.remove_trials_left_behind)
    except Exception:
        logger.exception("Couldn't remove the trial ranges left behind")
        return
    if removed:
        logger.info("Removed trial ranges left behind: %s", ", ".join(removed))


app = FastAPI(
    title="OCMER API",
    description="Offensive Cyber Mission Emulation Range API used by the CLI and the operator dashboard.",
    version="0.1.0",
    lifespan=lifespan,
)


@app.exception_handler(psycopg.OperationalError)
async def database_unavailable(request: Request, exc: psycopg.OperationalError) -> JSONResponse:
    # The error text can name the database host and user, so it goes to the log, not to the caller.
    logger.error("Database unavailable for %s %s: %s", request.method, request.url.path, exc)
    return JSONResponse(status_code=503, content={"detail": "The database is not reachable."})


@app.exception_handler(RangeOperationError)
async def docker_unavailable(request: Request, exc: RangeOperationError) -> JSONResponse:
    # The error text has the Docker commands that failed, so it goes to the log, not to the caller.
    logger.error("Docker unavailable for %s %s: %s", request.method, request.url.path, exc)
    return JSONResponse(status_code=502, content=range_examples.RANGES_UNAVAILABLE)


@app.exception_handler(ScenarioValidationError)
async def scenario_invalid(
    request: Request,
    exc: ScenarioValidationError,
) -> JSONResponse:
    scenario_id = None

    try:
        payload = await request.json()
    except ValueError:
        payload = None

    if isinstance(payload, dict):
        value = payload.get("scenario_id")
        if isinstance(value, str):
            scenario_id = value

    request_id = log_scenario_rejection(
        source=f"{request.method} {request.url.path}",
        scenario_id=scenario_id,
        reason=str(exc),
        errors=exc.errors,
    )

    errors = [
        FieldError(
            path=issue.path,
            message=issue.message,
            type=issue.error_type,
        )
        for issue in exc.errors
    ]
    body = ScenarioInvalid(detail=str(exc), errors=errors)

    return JSONResponse(
        status_code=422,
        content=body.model_dump(),
        headers={"X-Request-ID": request_id},
    )

@app.exception_handler(RequestValidationError)
async def invalid_request(
    request: Request,
    exc: RequestValidationError,
) -> JSONResponse:
    # Preserve FastAPI's existing response format.
    response = await request_validation_exception_handler(request, exc)

    # Only a submitted scenario can be rejected. GET /api/scenarios with a bad filter (5.5.5) is
    # just a bad request, so it isn't logged as a rejected scenario.
    if request.method != "POST" or request.url.path not in {
        "/api/scenarios",
        "/api/scenarios/validate",
        "/api/ollama/scenario",
    }:
        return response

    issues = [
        ValidationIssue(
            path=".".join(str(part) for part in error["loc"]),
            message=error["msg"],
            error_type=error["type"],
        )
        for error in exc.errors()
    ]

    scenario_id = None
    if isinstance(exc.body, dict):
        value = exc.body.get("scenario_id")
        if isinstance(value, str):
            scenario_id = value

    request_id = log_scenario_rejection(
        source=f"{request.method} {request.url.path}",
        scenario_id=scenario_id,
        reason="Request body failed validation.",
        errors=issues,
    )
    response.headers["X-Request-ID"] = request_id
    return response

app.include_router(runs.router)
app.include_router(failure_reporting.router)
app.include_router(scenarios.router)
app.include_router(ollama.router)
app.include_router(ranges.router)

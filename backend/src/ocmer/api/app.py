import logging
from contextlib import asynccontextmanager

import psycopg
from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from ocmer.api.routes import ollama, ranges, runs, scenarios
from ocmer.api.schemas import range_examples
from ocmer.api.schemas.saved_scenarios import FieldError, ScenarioInvalid
from ocmer.config import settings
from ocmer.db.setup import prepare_database
from ocmer.services.range_lifecycle import RangeOperationError
from ocmer.services.scenario_validation import ScenarioValidationError

logger = logging.getLogger("uvicorn.error")


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Runs once when the server starts, before it accepts any requests. On an empty
    # database this creates every table. If PostgreSQL can't be reached, the app
    # stops here with the error instead of starting and failing on every request.
    if settings.migrate_on_startup:
        created, applied = await run_in_threadpool(prepare_database, settings.database_url)
        if created:
            logger.info("Created the database")
        logger.info("Database migrations applied: %s", ", ".join(applied) if applied else "none, already up to date")
    yield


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
async def scenario_invalid(request: Request, exc: ScenarioValidationError) -> JSONResponse:
    # Every endpoint answers an invalid scenario the same way (5.5.1): every problem on one line in
    # "detail", which the dashboard shows as the error message, and each one with its field in "errors".
    errors = [FieldError(path=issue.path, message=issue.message, type=issue.error_type) for issue in exc.errors]
    body = ScenarioInvalid(detail=str(exc), errors=errors)
    return JSONResponse(status_code=422, content=body.model_dump())


app.include_router(runs.router)
app.include_router(scenarios.router)
app.include_router(ollama.router)
app.include_router(ranges.router)

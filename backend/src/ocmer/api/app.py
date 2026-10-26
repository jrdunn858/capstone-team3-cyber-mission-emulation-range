import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.concurrency import run_in_threadpool

from ocmer.api.routes import ollama, runs, scenarios
from ocmer.config import settings
from ocmer.db.setup import prepare_database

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
app.include_router(runs.router)
app.include_router(scenarios.router)
app.include_router(ollama.router)

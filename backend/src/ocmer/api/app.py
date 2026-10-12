from fastapi import FastAPI

from ocmer.api.routes import ollama, runs

app = FastAPI(
    title="OCMER API",
    description="Offensive Cyber Mission Emulation Range API used by the CLI and the operator dashboard.",
    version="0.1.0",
)
app.include_router(runs.router)
app.include_router(ollama.router)

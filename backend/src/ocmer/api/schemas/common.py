"""Schemas shared by all API endpoints."""

from pydantic import BaseModel


class ErrorResponse(BaseModel):
    """Body of every 4xx error response, e.g. {"detail": "Run run-unknown not found"}."""

    detail: str

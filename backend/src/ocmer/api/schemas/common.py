"""Schemas shared by all API endpoints."""

from typing import Any

from pydantic import BaseModel


class ErrorResponse(BaseModel):
    """Body of every 4xx error response, e.g. {"detail": "Run run-unknown not found"}."""

    detail: str


def example_response(description: str, value: Any, model: type | None = None) -> dict[str, Any]:
    """An OpenAPI response with an example body, for an endpoint's responses={...}."""
    response: dict[str, Any] = {"description": description, "content": {"application/json": {"example": value}}}
    if model is not None:
        response["model"] = model
    return response

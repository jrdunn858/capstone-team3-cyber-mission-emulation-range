"""Structured logging for rejected scenario inputs and AI candidates."""

import json
import logging
from collections.abc import Iterable
from uuid import uuid4

from ocmer.services.scenario_validation import ValidationIssue

logger = logging.getLogger("uvicorn.error")


def log_scenario_rejection(
    *,
    source: str,
    reason: str,
    request_id: str | None = None,
    scenario_id: str | None = None,
    template_id: str | None = None,
    errors: Iterable[ValidationIssue] = (),
) -> str:
    """Record a rejection and return its request identifier."""
    rejection_request_id = request_id or str(uuid4())

    record = {
        "event": "scenario_rejected",
        "request_id": rejection_request_id,
        "source": source,
        "scenario_id": scenario_id,
        "template_id": template_id,
        "reason": reason,
        "errors": [
            {
                "path": issue.path,
                "message": issue.message,
                "type": issue.error_type,
            }
            for issue in errors
        ],
    }

    logger.warning(
        "Scenario rejection: %s",
        json.dumps(record, ensure_ascii=True),
    )
    return rejection_request_id
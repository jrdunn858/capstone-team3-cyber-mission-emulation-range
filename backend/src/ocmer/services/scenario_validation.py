"""Validate AI candidates against the shared format and template catalog."""

import json
from typing import Any

from jsonschema import Draft202012Validator
from pydantic import ValidationError
from referencing import Registry, Resource

from ocmer.api.schemas.scenarios import Scenario
from ocmer.config import settings


class InvalidCandidateError(ValueError):
    """A generated scenario does not satisfy the approved rules."""


def validate_candidate(
    candidate: dict[str, Any],
    template_id: str,
    catalog: dict[str, Any],
) -> Scenario:
    template = next(
        (
            item
            for item in catalog["templates"]
            if item["template_id"] == template_id
        ),
        None,
    )
    if template is None:
        raise InvalidCandidateError("Unknown scenario template.")

    shared_path = (settings.data_dir / "scenario.schema.json").resolve()
    ai_path = (settings.data_dir / "ai" / "scenario.schema.json").resolve()

    shared_schema = json.loads(
        shared_path.read_text(encoding="utf-8-sig")
    )
    ai_schema = json.loads(
        ai_path.read_text(encoding="utf-8-sig")
    )

    Draft202012Validator.check_schema(shared_schema)
    Draft202012Validator.check_schema(ai_schema)

    ai_schema["$id"] = ai_path.as_uri()
    registry = Registry().with_resource(
        shared_path.as_uri(),
        Resource.from_contents(shared_schema),
    )
    validator = Draft202012Validator(ai_schema, registry=registry)

    error = next(validator.iter_errors(candidate), None)
    if error is not None:
        raise InvalidCandidateError(
            "The candidate does not match the approved AI scenario schema."
        )

    try:
        scenario = Scenario.model_validate(candidate)
    except ValidationError as exc:
        raise InvalidCandidateError(
            "The candidate does not satisfy the shared scenario rules."
        ) from exc

    for field in catalog["generation_policy"]["fixed_fields"]:
        if candidate.get(field) != template["scenario"][field]:
            raise InvalidCandidateError(
                f"The candidate changed fixed field '{field}' "
                f"for template '{template_id}'."
            )

    return scenario
"""Shared scenario validation library (tickets 2.2.1, 2.2.2, and 3.2).

Used by the CLI, the AI planner (Epic 3), the API (Epic 5) and the run/storage
workflow to validate scenario definitions against the shared scenario schema
(tickets 2.1.1 and 2.1.2), the Epic 1 target template catalog (ticket 2.2.2),
and the AI planner's approved template catalog (ticket 3.2).

When a valid scenario is checked, validation passes and returns a validated
``Scenario`` model; when it violates the schema or names an unknown target
template, validation fails with ``ScenarioValidationError`` (or
``InvalidCandidateError`` for AI template rules) so a run cannot start from an
invalid scenario.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from jsonschema import Draft202012Validator
from pydantic import ValidationError
from referencing import Registry, Resource

from ocmer.api.schemas.scenarios import Scenario
from ocmer.config import settings
from ocmer.services.target_types import TARGET_TYPES

# Epic 1 target template catalog: the target types (1.8.1, ocmer.services.target_types), each of which
# has its row in the target_templates table (migrations 0002 and 0012; a test keeps the two the same).
EPIC1_TEMPLATE_CATALOG: frozenset[str] = frozenset(TARGET_TYPES)

# The shared scenario format (2.1.1), in the data folder.
SCENARIO_SCHEMA_FILE = "scenario.schema.json"

# Matches a Markdown code block like ```json ... ``` or ``` ... ``` so raw LLM
# output with code blocks can be read before parsing it as JSON.
_CODE_FENCE_PATTERN = re.compile(
    r"^\s*```(?:json)?\s*\n(.*?)\n\s*```\s*$",
    re.DOTALL | re.IGNORECASE,
)


@dataclass(frozen=True)
class ValidationIssue:
    """One validation failure on a scenario field."""

    path: str
    message: str
    error_type: str


@dataclass(frozen=True)
class ValidationResult:
    """Non-throwing validation outcome returned by ``check_scenario``."""

    valid: bool
    scenario: Scenario | None
    errors: tuple[ValidationIssue, ...] = ()

    @property
    def error_messages(self) -> list[str]:
        # Format each issue as "field.path: message" for human-readable output.
        return [
            f"{issue.path}: {issue.message}" if issue.path else issue.message
            for issue in self.errors
        ]


class ScenarioValidationError(ValueError):
    """Raised when a scenario violates the shared scenario schema (2.1.1 / 2.1.2)."""

    def __init__(
        self,
        message: str,
        *,
        errors: list[ValidationIssue] | tuple[ValidationIssue, ...] = (),
    ) -> None:
        # Store errors as an immutable tuple so callers can inspect individual field failures.
        self.errors: tuple[ValidationIssue, ...] = tuple(errors)
        super().__init__(message)

    def to_dict(self) -> dict[str, Any]:
        """Serialize the validation failure for CLI or API responses."""
        return {
            "valid": False,
            "detail": str(self),
            "errors": [
                {
                    "path": issue.path,
                    "message": issue.message,
                    "type": issue.error_type,
                }
                for issue in self.errors
            ],
        }


class UnknownTargetTemplate(ScenarioValidationError, LookupError):
    """The scenario names a target template that is not in the Epic 1 template catalog."""


class InvalidCandidateError(ScenarioValidationError):
    """A generated AI scenario does not satisfy the approved template rules."""


def _format_loc(loc: tuple[int | str, ...]) -> str:
    """Turn a Pydantic or JSON Schema path tuple into a readable dotted path."""
    # Empty location tuples refer to a top-level problem with the whole payload.
    if not loc:
        return "<root>"
    parts: list[str] = []
    for item in loc:
        # Format list indices like test_cases[0] instead of test_cases.0.
        if isinstance(item, int):
            if parts:
                parts[-1] = f"{parts[-1]}[{item}]"
            else:
                parts.append(f"[{item}]")
        else:
            parts.append(str(item))
    return ".".join(parts)


def _issues_from_pydantic(exc: ValidationError) -> list[ValidationIssue]:
    """Convert Pydantic's ValidationError entries into our shared ValidationIssue list."""
    issues: list[ValidationIssue] = []
    for err in exc.errors():
        loc = tuple(err.get("loc", ()))
        path = _format_loc(loc)
        msg = str(err.get("msg", "Invalid value"))
        err_type = str(err.get("type", "validation_error"))
        issues.append(ValidationIssue(path=path, message=msg, error_type=err_type))
    return issues


def _build_error(issues: list[ValidationIssue]) -> ScenarioValidationError:
    """Create a ScenarioValidationError with a single-line summary and structured issues."""
    if not issues:
        return ScenarioValidationError("Scenario validation failed.")
    # Join all field errors into one message so logs and CLI output show every problem at once.
    summary = "; ".join(
        f"{issue.path}: {issue.message}" if issue.path else issue.message
        for issue in issues
    )
    return ScenarioValidationError(
        f"Scenario validation failed ({len(issues)} error(s)): {summary}",
        errors=issues,
    )


def load_scenario_schema() -> dict[str, Any] | None:
    """The shared scenario format (data/scenario.schema.json), or None when the file isn't there.

    Read from the data folder on every call, so a change to the file applies at once. validate_scenario
    checks scenarios against it, and GET /api/scenarios/schema serves it to the dashboard's New scenario
    form (5.5.2), so the two always use the same file. A file that isn't valid JSON raises ValueError.
    """
    path = (settings.data_dir / SCENARIO_SCHEMA_FILE).resolve()
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _strip_code_fence(raw: str) -> str:
    """Strip optional ```json ... ``` markdown fences from AI planner output."""
    # If the entire string is wrapped in a Markdown code fence, extract only the inner JSON text.
    match = _CODE_FENCE_PATTERN.match(raw)
    if match is not None:
        return match.group(1)
    return raw


def validate_scenario(
    candidate: Scenario | Mapping[str, Any] | str | bytes | Path,
    *,
    allowed_templates: Iterable[str] | None = None,
) -> Scenario:
    """Validate a scenario from a dict, JSON string/bytes, file Path or Scenario.

    Shared validator used by the CLI, the AI planner (Epic 3), the API (Epic 5)
    and database/run workflows. Returns a validated ``Scenario`` instance on
    success or raises ``ScenarioValidationError`` when the input cannot be
    parsed, violates the scenario schema, or names an unknown target template
    (ticket 2.2.2).
    """
    # When given a file path, read the file first and validate its contents.
    if isinstance(candidate, Path):
        return validate_scenario_file(candidate, allowed_templates=allowed_templates)

    data: Any = candidate
    # Raw strings or bytes come from CLI files, stdin, or LLM responses and need JSON parsing first.
    if isinstance(candidate, (str, bytes)):
        text = (
            candidate.decode("utf-8", errors="replace")
            if isinstance(candidate, bytes)
            else candidate
        )
        # Strip surrounding Markdown fences and whitespace before checking if the text is empty.
        cleaned = _strip_code_fence(text).strip()
        if not cleaned:
            raise _build_error(
                [
                    ValidationIssue(
                        path="<root>",
                        message="Scenario input is empty.",
                        error_type="json_invalid",
                    )
                ]
            )
        # Parse the raw JSON text and report line/column numbers if the syntax is broken.
        try:
            data = json.loads(cleaned)
        except json.JSONDecodeError as exc:
            raise _build_error(
                [
                    ValidationIssue(
                        path="<root>",
                        message=f"Invalid JSON: {exc.msg} (line {exc.lineno}, column {exc.colno})",
                        error_type="json_invalid",
                    )
                ]
            ) from exc
    elif isinstance(candidate, Scenario):
        # Convert an existing Scenario instance back into a plain dict so all rules re-run cleanly.
        data = candidate.model_dump(exclude_none=True)

    # Reject JSON arrays, numbers, or primitives before passing the payload to schema validation.
    if not isinstance(data, Mapping):
        raise _build_error(
            [
                ValidationIssue(
                    path="<root>",
                    message="Scenario must be a JSON object.",
                    error_type="model_type",
                )
            ]
        )

    try:
        # Check against data/scenario.schema.json first when the schema file is available.
        shared_schema = load_scenario_schema()
        if shared_schema is not None:
            Draft202012Validator.check_schema(shared_schema)
            schema_validator = Draft202012Validator(shared_schema)
            schema_errors = list(schema_validator.iter_errors(dict(data)))
            if schema_errors:
                # Let Pydantic format the field errors when it also catches them, or fall back to jsonschema's errors.
                try:
                    Scenario.model_validate(dict(data))
                except ValidationError as exc:
                    raise _build_error(_issues_from_pydantic(exc)) from exc
                raise _build_error(
                    [
                        ValidationIssue(
                            path=_format_loc(tuple(err.path)),
                            message=err.message,
                            error_type="json_schema",
                        )
                        for err in schema_errors
                    ]
                )
        # Validate with the Pydantic Scenario model, which also enforces unique test_case_id values (2.1.2).
        scenario = Scenario.model_validate(dict(data))
    except ValidationError as exc:
        raise _build_error(_issues_from_pydantic(exc)) from exc

    # Check target_template against the Epic 1 template catalog (ticket 2.2.2).
    allowed = (
        frozenset(allowed_templates)
        if allowed_templates is not None
        else EPIC1_TEMPLATE_CATALOG
    )
    if scenario.target_template not in allowed:
        issue = ValidationIssue(
            path="target_template",
            message=(
                f"Unknown target_template {scenario.target_template!r}; "
                f"expected one of: {', '.join(sorted(allowed))}."
            ),
            error_type="unknown_target_template",
        )
        raise UnknownTargetTemplate(
            f"Scenario validation failed (1 error(s)): {issue.path}: {issue.message}",
            errors=[issue],
        )

    return scenario


def validate_scenario_file(
    path: str | Path,
    *,
    allowed_templates: Iterable[str] | None = None,
) -> Scenario:
    """Read and validate a scenario JSON file from disk."""
    file_path = Path(path)
    # Turn missing or unreadable files into a ScenarioValidationError instead of a raw OSError.
    try:
        raw = file_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise _build_error(
            [
                ValidationIssue(
                    path=str(file_path),
                    message=f"Could not read scenario file: {exc}",
                    error_type="file_error",
                )
            ]
        ) from exc
    return validate_scenario(raw, allowed_templates=allowed_templates)


def load_scenario_file(path: str | Path) -> Scenario:
    """Load and validate a scenario JSON file from disk (task 2.3.1)."""
    return validate_scenario_file(path)


def validate_candidate_scenario(
    candidate: Scenario | Mapping[str, Any] | str | bytes,
    *,
    allowed_templates: Iterable[str] | None = None,
) -> Scenario:
    """Validate an AI planner candidate scenario against the shared scenario schema."""
    return validate_scenario(candidate, allowed_templates=allowed_templates)


def check_scenario(
    candidate: Scenario | Mapping[str, Any] | str | bytes | Path,
    *,
    allowed_templates: Iterable[str] | None = None,
) -> ValidationResult:
    """Check a scenario without raising, returning a ``ValidationResult``."""
    # Catch ScenarioValidationError so callers that prefer a boolean result don't need try/except.
    try:
        scenario = validate_scenario(candidate, allowed_templates=allowed_templates)
    except ScenarioValidationError as exc:
        return ValidationResult(valid=False, scenario=None, errors=exc.errors)
    return ValidationResult(valid=True, scenario=scenario, errors=())


def validate_candidate(
    candidate: dict[str, Any],
    template_id: str,
    catalog: dict[str, Any],
) -> Scenario:
    """Validate an AI candidate against the shared schema and approved catalog."""
    template = next(
        (
            item
            for item in catalog["templates"]
            if item["template_id"] == template_id
        ),
        None,
    )
    if template is None:
        issue = ValidationIssue(
            path="template_id",
            message=f"Unknown scenario template: {template_id!r}.",
            error_type="unknown_scenario_template",
        )
        raise InvalidCandidateError(
            issue.message,
            errors=[issue],
        )

    shared_path = (settings.data_dir / "scenario.schema.json").resolve()
    ai_path = (
        settings.data_dir / "ai" / "scenario.schema.json"
    ).resolve()

    shared_schema = json.loads(
        shared_path.read_text(encoding="utf-8-sig")
    )
    ai_schema = json.loads(
        ai_path.read_text(encoding="utf-8-sig")
    )

    Draft202012Validator.check_schema(shared_schema)
    Draft202012Validator.check_schema(ai_schema)

    # Resolve the AI schema's shared-schema reference locally.
    ai_schema["$id"] = ai_path.as_uri()
    registry = Registry().with_resource(
        shared_path.as_uri(),
        Resource.from_contents(shared_schema),
    )
    validator = Draft202012Validator(ai_schema, registry=registry)

    # Include field paths and reasons for AI schema failures.
    schema_errors = list(validator.iter_errors(candidate))
    if schema_errors:
        issues = [
            ValidationIssue(
                path=_format_loc(tuple(error.path)),
                message=error.message,
                error_type=f"ai_schema_{error.validator}",
            )
            for error in schema_errors
        ]
        raise InvalidCandidateError(
            str(_build_error(issues)),
            errors=issues,
        )

    # Apply shared rules, including unique test-case IDs.
    try:
        scenario = validate_scenario(candidate)
    except ScenarioValidationError as exc:
        raise InvalidCandidateError(
            str(exc),
            errors=exc.errors,
        ) from exc

    # Report every fixed field changed from the selected template.
    fixed_field_issues = [
        ValidationIssue(
            path=field,
            message=(
                f"The candidate changed fixed field '{field}' "
                f"for template '{template_id}'."
            ),
            error_type="fixed_field_changed",
        )
        for field in catalog["generation_policy"]["fixed_fields"]
        if candidate.get(field) != template["scenario"][field]
    ]
    if fixed_field_issues:
        raise InvalidCandidateError(
            str(_build_error(fixed_field_issues)),
            errors=fixed_field_issues,
        )

    return scenario
"""Shared scenario validator (ticket 2.2.1).

Used by the CLI, the AI planner (Epic 3), the API (Epic 5) and the run/storage
workflow to validate scenario definitions against the shared scenario schema
(tickets 2.1.1 and 2.1.2).

When a valid scenario is checked, validation passes and returns a validated
``Scenario`` model; when it violates the schema, validation fails with
``ScenarioValidationError`` (including structured issue details) so a run
cannot start from an invalid scenario.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from pydantic import ValidationError

from ocmer.api.schemas.scenarios import Scenario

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


def _format_loc(loc: tuple[int | str, ...]) -> str:
    if not loc:
        return "<root>"
    parts: list[str] = []
    for item in loc:
        if isinstance(item, int):
            if parts:
                parts[-1] = f"{parts[-1]}[{item}]"
            else:
                parts.append(f"[{item}]")
        else:
            parts.append(str(item))
    return ".".join(parts)


def _issues_from_pydantic(exc: ValidationError) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    for err in exc.errors():
        loc = tuple(err.get("loc", ()))
        path = _format_loc(loc)
        msg = str(err.get("msg", "Invalid value"))
        err_type = str(err.get("type", "validation_error"))
        issues.append(ValidationIssue(path=path, message=msg, error_type=err_type))
    return issues


def _build_error(issues: list[ValidationIssue]) -> ScenarioValidationError:
    if not issues:
        return ScenarioValidationError("Scenario validation failed.")
    summary = "; ".join(
        f"{issue.path}: {issue.message}" if issue.path else issue.message
        for issue in issues
    )
    return ScenarioValidationError(
        f"Scenario validation failed ({len(issues)} error(s)): {summary}",
        errors=issues,
    )


def _strip_code_fence(raw: str) -> str:
    """Strip optional ```json ... ``` markdown fences from AI planner output."""
    match = _CODE_FENCE_PATTERN.match(raw)
    if match is not None:
        return match.group(1)
    return raw


def validate_scenario(
    candidate: Scenario | Mapping[str, Any] | str | bytes | Path,
) -> Scenario:
    """Validate a scenario from a dict, JSON string/bytes, file Path or Scenario.

    Shared validator used by the CLI, the AI planner (Epic 3), the API (Epic 5)
    and database/run workflows. Returns a validated ``Scenario`` instance on
    success or raises ``ScenarioValidationError`` when the input cannot be
    parsed or violates the scenario schema.
    """
    if isinstance(candidate, Path):
        return validate_scenario_file(candidate)

    data: Any = candidate
    if isinstance(candidate, (str, bytes)):
        text = (
            candidate.decode("utf-8", errors="replace")
            if isinstance(candidate, bytes)
            else candidate
        )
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
        data = candidate.model_dump(exclude_none=True)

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
        return Scenario.model_validate(dict(data))
    except ValidationError as exc:
        raise _build_error(_issues_from_pydantic(exc)) from exc


def validate_scenario_file(path: str | Path) -> Scenario:
    """Read and validate a scenario JSON file from disk."""
    file_path = Path(path)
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
    return validate_scenario(raw)


def validate_candidate_scenario(
    candidate: Scenario | Mapping[str, Any] | str | bytes,
) -> Scenario:
    """Validate an AI planner candidate scenario using the shared validator."""
    return validate_scenario(candidate)


def check_scenario(
    candidate: Scenario | Mapping[str, Any] | str | bytes | Path,
) -> ValidationResult:
    """Check a scenario without raising, returning a ``ValidationResult``."""
    try:
        scenario = validate_scenario(candidate)
    except ScenarioValidationError as exc:
        return ValidationResult(valid=False, scenario=None, errors=exc.errors)
    return ValidationResult(valid=True, scenario=scenario, errors=())


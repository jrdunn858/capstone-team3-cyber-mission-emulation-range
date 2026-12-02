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

from ocmer.api.schemas.authoring import AuthoringPolicy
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


# ---- Drafts the AI writes itself (3.7) ------------------------------------------------------------

# A command's text: printable ASCII on one line, so what the reviewer reads is exactly what runs, with
# no hidden, right-to-left or look-alike characters.
_PRINTABLE_LINE = re.compile(r"[\x20-\x7e]*")

# Commands an AI-written step may never run, whatever the goal, and why. They're matched as a command's
# first word: at the start, or after ; & | ( ` $( or !, past any NAME=value settings.
_REFUSED_COMMANDS = {
    "docker": "it runs docker",
    "nohup": "it leaves a command running after the step",
    "setsid": "it leaves a command running after the step",
    "disown": "it leaves a command running after the step",
    "shutdown": "it shuts the container down",
    "reboot": "it shuts the container down",
    "halt": "it shuts the container down",
    "poweroff": "it shuts the container down",
    "eval": "it runs text as a command",
    "mkfs": "it formats a file system",
}

# Refused wherever they are in a command, and why.
_REFUSED_PATTERNS = (
    (re.compile(r"&\s*$"), "it leaves a command running in the background (a trailing &)"),
    (re.compile(r"/proc/sysrq-trigger"), "it writes to /proc/sysrq-trigger"),
    (re.compile(r"\bkill\s+(?:-\w+\s+)*-?1(?!\w)"), "it signals every process, or the container's first one"),
    (re.compile(r":\s*\(\s*\)\s*\{"), "it has a fork bomb's shape"),
    (re.compile(r"\bbase64\s+(?:-d|--decode)\b.*\|\s*(?:ba)?sh\b"), "it runs decoded text as a command"),
    (re.compile(r"\brm\s+(?:-\w+\s+)*/(?:\*|\s|$)"), "it deletes from /"),
)

# Where a command's own commands start, for _command_words.
_COMMAND_START = re.compile(r"\$\(|&&|\|\||[;&|`()!]")
_SETTING = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")


def validate_authored_candidate(
    candidate: Scenario | Mapping[str, Any],
    policy: AuthoringPolicy,
) -> Scenario:
    """Check a scenario the AI wrote itself (3.7): the shared format, then the authoring policy.

    Draft with AI's written drafts pass this before they're saved for a person to review. The shared
    check comes first, as for every scenario. Then the policy (data/ai/authoring-policy.json) holds
    the draft to what the AI was told: the policy's target; only profile, replicas and tool_image as
    settings, each one of the policy's choices, the tool image from its approved list; no more test
    cases or steps than its limits, and every test case with at least one step; each step's time
    limit, and all of them together, within its limits; and each command printable ASCII on one line,
    within its length, and never one of the commands refused for every draft (_REFUSED_COMMANDS,
    _REFUSED_PATTERNS). Every problem is reported, with its field, in InvalidCandidateError.
    """
    try:
        scenario = validate_scenario(candidate)
    except ScenarioValidationError as exc:
        raise InvalidCandidateError(str(exc), errors=exc.errors) from exc

    issues: list[ValidationIssue] = []

    def problem(path: str, message: str, error_type: str) -> None:
        issues.append(ValidationIssue(path=path, message=message, error_type=f"ai_policy_{error_type}"))

    if scenario.target_template != policy.target_template:
        problem("target_template", f"AI drafts are written for {policy.target_template} only.", "target")

    config = scenario.environment_config
    for name in sorted(set(config) - {"profile", "replicas", "tool_image"}):
        problem(f"environment_config.{name}", "AI drafts may set only profile, replicas and tool_image.", "setting")
    if "profile" in config and config["profile"] not in policy.profiles:
        problem("environment_config.profile", f"AI drafts may use only these profiles: {', '.join(policy.profiles)}.", "profile")
    if "replicas" in config and config["replicas"] not in policy.replicas:
        problem("environment_config.replicas", f"AI drafts may start {policy.replicas[0]} to {policy.replicas[-1]} targets.", "replicas")
    if scenario.tool_image is not None and scenario.tool_image not in policy.tool_image_names:
        approved = ", ".join(policy.tool_image_names) or "none"
        problem("environment_config.tool_image", f"AI drafts may use only an approved tool image: {approved}.", "tool_image")

    limits = policy.limits
    if len(scenario.test_cases) > limits.max_test_cases:
        problem("test_cases", f"AI drafts may have at most {limits.max_test_cases} test cases.", "too_many_test_cases")
    total_seconds = 0
    for case_index, test_case in enumerate(scenario.test_cases):
        case_path = f"test_cases[{case_index}]"
        steps = test_case.steps or []
        if not steps:
            problem(f"{case_path}.steps", "Each test case the AI writes needs at least one step.", "no_steps")
        elif len(steps) > limits.max_steps_per_test_case:
            problem(
                f"{case_path}.steps",
                f"AI drafts may have at most {limits.max_steps_per_test_case} steps in a test case.",
                "too_many_steps",
            )
        for step_index, step in enumerate(steps):
            step_path = f"{case_path}.steps[{step_index}]"
            total_seconds += step.time_limit_seconds
            if step.time_limit_seconds > limits.max_step_seconds:
                problem(
                    f"{step_path}.timeout_seconds",
                    f"An AI-written step may run for at most {limits.max_step_seconds} seconds.",
                    "step_time",
                )
            if len(step.command) > limits.max_command_chars:
                problem(
                    f"{step_path}.command",
                    f"An AI-written command may be at most {limits.max_command_chars} characters.",
                    "command_length",
                )
            if not _PRINTABLE_LINE.fullmatch(step.command):
                problem(
                    f"{step_path}.command",
                    "An AI-written command must be printable ASCII on one line, so it reads as it runs.",
                    "command_characters",
                )
            refused = _refusal(step.command)
            if refused is not None:
                problem(f"{step_path}.command", f"Refused: {refused}.", "refused_command")
            expected = step.expected_output
            if expected is not None and (
                len(expected) > limits.max_expected_output_chars or not _PRINTABLE_LINE.fullmatch(expected)
            ):
                problem(
                    f"{step_path}.expected_output",
                    f"AI-written expected text must be printable ASCII on one line, at most "
                    f"{limits.max_expected_output_chars} characters.",
                    "expected_output",
                )
    if total_seconds > limits.max_total_step_seconds:
        problem(
            "test_cases",
            f"An AI draft's steps may take at most {limits.max_total_step_seconds} seconds together, "
            f"not {total_seconds}.",
            "total_time",
        )

    if issues:
        raise InvalidCandidateError(str(_build_error(issues)), errors=issues)
    return scenario


def _refusal(command: str) -> str | None:
    """Why a command is refused for every AI draft, or None when it isn't."""
    for word in _command_words(command):
        name = word.rsplit("/", 1)[-1]
        if name in _REFUSED_COMMANDS:
            return _REFUSED_COMMANDS[name]
        if name.startswith("mkfs."):
            return _REFUSED_COMMANDS["mkfs"]
    for pattern, why in _REFUSED_PATTERNS:
        if pattern.search(command):
            return why
    return None


def _command_words(command: str) -> list[str]:
    """The first word of each command in a command line: at the start, and after ; & | ( ` $( and !.

    NAME=value settings before a command are skipped. Quotes aren't parsed, so a separator inside
    quotes starts a "command" too, which only makes the checks stricter.
    """
    words = []
    for part in _COMMAND_START.split(command):
        tokens = [token for token in part.split() if not _SETTING.match(token)]
        if tokens:
            words.append(tokens[0])
    return words


@dataclass(frozen=True)
class ReviewFlag:
    """Something a reviewer should look at in one step of an AI-written draft (3.7). It's a hint, not a refusal."""

    test_case_id: str
    step: int  # its number in the test case, from 1
    kind: str  # no_check, reads_only, prints_expected, grep_finds_itself, missing_command or changes_target
    message: str


# Commands that print whatever they find and succeed: a step of only these, with no expected text, can't fail.
_ALWAYS_SUCCEED = frozenset(
    {"echo", "printf", "true", ":", "date", "id", "whoami", "hostname", "uname", "ps", "df", "du", "free",
     "env", "printenv"}
)
# Commands that read or pass text on, and fail at most when there's nothing to read: a step of only these
# and the ones above, with no expected text, checks only that it could read.
_READ_ONLY = frozenset({".", "source", "cat", "ls", "stat", "head", "tail", "file", "sort", "uniq", "wc", "cut", "tr"})
# Commands that change the target, and the options that make dpkg, sed and perl do so.
_CHANGING = frozenset(
    {"rm", "mv", "cp", "chmod", "chown", "chgrp", "touch", "mkdir", "rmdir", "ln", "truncate", "dd", "tee",
     "useradd", "userdel", "usermod", "groupadd", "passwd", "apt", "apt-get", "kill", "pkill", "killall"}
)
_CHANGING_WITH = {"dpkg": re.compile(r"\s(?:-i|-r|-P|--install|--remove|--purge)\b"), "sed": re.compile(r"\s-i"), "perl": re.compile(r"\s-i")}
# Writing to a file with > or >>, other than to /dev/null or to another output (2>&1). Looked for
# outside quotes, so a comparison such as awk '$1 > 5' isn't taken for one.
_WRITES_FILE = re.compile(r"(?<![0-9&<])>{1,2}\s*(?!&|/dev/null\b)\S")
_QUOTED = re.compile(r"'[^']*'|\"[^\"]*\"")


def review_flags(scenario: Scenario, policy: AuthoringPolicy | None = None) -> list[ReviewFlag]:
    """What a reviewer should look at in each step of an AI-written draft, in order (3.7).

    The review page shows these beside the steps. Each is a hint about a step that's easy to approve
    without noticing, not a refusal: one whose command can't fail and has no expected text
    (no_check); one that only reads a file, with no expected text, so nothing it says is checked
    (reads_only); one whose expected text is in a command that prints it (prints_expected); one that
    pipes ps to grep, which finds the grep itself (grep_finds_itself); one that runs a command the
    authoring policy says its container doesn't have, so it fails every time, or with ! passes every
    time (missing_command, only with the policy); and one that changes the target (changes_target).
    """
    tool = next((tool for tool in policy.tool_images if tool.image == scenario.tool_image), None) if policy else None
    flags = []
    for test_case in scenario.test_cases:
        for number, step in enumerate(test_case.steps or [], start=1):
            if policy is None:
                missing: tuple[str, frozenset[str]] | None = None
            elif step.runs_in_tool:
                missing = ("tool container", frozenset(tool.missing_commands)) if tool else None
            else:
                missing = ("target", frozenset(policy.target.missing_commands))
            for kind, message in _step_flags(step.command, step.expected_output, step.expected_exit_code, missing):
                flags.append(ReviewFlag(test_case.test_case_id, number, kind, message))
    return flags


def _step_flags(
    command: str,
    expected_output: str | None,
    expected_exit_code: int,
    missing: tuple[str, frozenset[str]] | None = None,
) -> list[tuple[str, str]]:
    words = [word.rsplit("/", 1)[-1] for word in _command_words(command)]
    flags = []
    if missing is not None:
        place, lacks = missing
        used = sorted({word for word in words if word in lacks})
        if used:
            flags.append(
                (
                    "missing_command",
                    f"The {place} doesn't have {', '.join(used)}, so this step fails every time, or with ! in front "
                    "passes every time.",
                )
            )
    if expected_output is None and expected_exit_code == 0 and "!" not in command and words:
        if all(word in _ALWAYS_SUCCEED for word in words):
            flags.append(("no_check", "Passes whenever it runs: the command can't fail, and there's no expected text."))
        elif all(word in _ALWAYS_SUCCEED or word in _READ_ONLY for word in words):
            flags.append(("reads_only", "Only checks that it can read this: nothing it says is checked."))
    if expected_output is not None and expected_output in command and {"echo", "printf"} & set(words):
        flags.append(("prints_expected", "The expected text is in the command, which prints it: check it isn't just printing it."))
    if "ps" in words and "grep" in words:
        flags.append(("grep_finds_itself", "ps piped to grep also finds the grep itself, so it matches whether or not the program runs."))
    changing = sorted(
        {word for word in words if word in _CHANGING}
        | {word for word, option in _CHANGING_WITH.items() if word in words and option.search(command)}
    )
    if changing or _WRITES_FILE.search(_QUOTED.sub("''", command)):
        what = ", ".join(changing) if changing else "writes a file"
        flags.append(("changes_target", f"Changes the target ({what})."))
    return flags
"""Request and response schemas for saved scenarios: saving one and approving or rejecting its plan
(5.5.1), listing, reading and deleting them (5.5.5), and the examples the New scenario form can start
from (5.5.2).

A scenario file (ocmer.api.schemas.scenarios.Scenario) is saved as one test plan, and the plan's
approval status says whether it can be run. The API names the plan by its scenario_id, the same ID
a run shows as RunSummary.scenario_id, so a saved scenario and its plan are one thing here.
"""

from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from ocmer.api.schemas.ai_scenarios import ScenarioGenerateRequest
from ocmer.api.schemas.runs import CleanupStatus, TestCaseResult
from ocmer.api.schemas.scenarios import Scenario


class ApprovalStatus(StrEnum):
    """Whether a saved scenario can be run. Only an approved one can. A decision stands until the contents change."""

    PENDING_APPROVAL = "pending_approval"  # An AI draft waiting for a person to approve or reject it.
    APPROVED = "approved"  # Can be run. A scenario a person wrote is approved when it's saved.
    REJECTED = "rejected"  # Can never be run.


class SavedScenario(BaseModel):
    """The scenario that was just saved."""

    scenario_id: str
    scenario_name: str
    approval_status: ApprovalStatus = Field(description="approved, since a person wrote the scenario.")


# How Draft with AI makes a draft: copied from one of the approved templates (3.2), or written by the AI (3.7).
DraftMode = Literal["template", "write"]


class DraftRequest(ScenarioGenerateRequest):
    """What POST /api/scenarios/drafts takes: the goal (1 to 1,000 characters), and how to draft it."""

    mode: DraftMode = Field(
        default="template",
        description=(
            "template, the default: the AI planner picks one of its approved templates for the goal and "
            "copies its test cases. write: the AI writes the test cases and their steps for the goal "
            "itself, within the authoring policy (3.7)."
        ),
    )


class SavedDraft(SavedScenario):
    """An AI draft that was just saved, waiting for a person to approve or reject it (5.5.2, 3.7)."""

    scenario_id: str = Field(
        description="The draft's ID: the AI's, or with -2, -3... added when a saved scenario already has it."
    )
    scenario_name: str = Field(
        description="The draft's name: the AI's, or with (2), (3)... added when a saved scenario already has it."
    )
    approval_status: ApprovalStatus = Field(
        description="pending_approval: it can't be run until a person approves it on its review page."
    )
    mode: DraftMode = Field(description="How it was drafted: template or write.")
    template_id: str | None = Field(
        description="The AI catalog template the draft was copied from; null for a draft the AI wrote."
    )
    model: str = Field(description="The Ollama model that drafted it.")


class StepFlag(BaseModel):
    """Something a reviewer should look at in one step of a draft the AI wrote (3.7). A hint, not a refusal."""

    test_case_id: str
    step: int = Field(ge=1, description="The step's number in its test case, from 1.")
    kind: Literal[
        "no_check", "reads_only", "prints_expected", "grep_finds_itself", "missing_command", "changes_target"
    ] = Field(
        description=(
            "no_check: the command can't fail and there's no expected text. reads_only: it only reads, with no "
            "expected text, so nothing it says is checked. prints_expected: the expected text is in a command "
            "that prints it. grep_finds_itself: ps piped to grep, which finds the grep itself. missing_command: "
            "it runs a command its container doesn't have, so it fails every time, or with ! passes every "
            "time. changes_target: it changes the target."
        )
    )
    message: str = Field(description="What to look at, in words.")


class DraftOriginInfo(BaseModel):
    """Where an AI draft came from (3.7), for its review page."""

    mode: DraftMode = Field(description="template: copied from an approved template. write: written by the AI.")
    goal: str = Field(description="The goal the draft was made for, as typed.")
    model: str = Field(description="The Ollama model that drafted it.")
    template_id: str | None = Field(description="The template it was copied from; null for a draft the AI wrote.")
    flags: list[StepFlag] = Field(
        default_factory=list,
        description="For a draft the AI wrote: what a reviewer should look at, step by step. Empty otherwise.",
    )


class ApprovalCounts(BaseModel):
    """How many saved scenarios have each approval status. A status no scenario has counts 0."""

    approved: int = Field(ge=0)
    pending_approval: int = Field(ge=0)
    rejected: int = Field(ge=0)


class ScenarioSummary(BaseModel):
    """One saved scenario as shown when listing scenarios (2.3.2, and GET /api/scenarios in 5.5.5)."""

    scenario_id: str
    scenario_name: str
    target_template: str = Field(description="Target template from the Epic 1 catalog, e.g. linux-basic.")
    approval_status: ApprovalStatus
    run_count: int = Field(ge=0, description="How many runs it has had. Only a scenario with none can be deleted.")


class FieldError(BaseModel):
    """One problem with a scenario, and the field it's in."""

    path: str = Field(
        description='The field, e.g. "test_cases[0].action", or "<root>" for the scenario as a whole.'
    )
    message: str = Field(description="What's wrong with it.")
    type: str = Field(description="The kind of problem, e.g. missing, string_too_short or unknown_target_template.")


class ScenarioInvalid(BaseModel):
    """Body of the 422 for a scenario that isn't valid. Nothing was saved."""

    detail: str = Field(description="Every problem on one line, for showing as a single message.")
    errors: list[FieldError] = Field(description="One entry per problem, for showing each next to its field.")


class ApproveRequest(BaseModel):
    # Spaces at either end are removed first, so a name or reason of only spaces is rejected.
    model_config = ConfigDict(str_strip_whitespace=True)

    decided_by: str = Field(
        default="operator",
        min_length=1,
        max_length=100,
        description="Who is deciding, as typed. Not verified: there are no user accounts yet.",
    )
    reason: str | None = Field(default=None, min_length=1, max_length=500, description="Optional note.")


class RejectRequest(ApproveRequest):
    reason: str = Field(min_length=1, max_length=500, description="Why the plan is rejected.")


class PlanDecision(BaseModel):
    """A saved scenario's approval status, and who decided it, when and why."""

    scenario_id: str
    approval_status: ApprovalStatus
    decided_by: str | None = Field(
        description="null for a scenario a person wrote and saved, which is approved without a review."
    )
    decided_at: datetime | None = Field(description="UTC time of the decision; null when decided_by is.")
    reason: str | None = Field(description="Why it was rejected, or the note left with an approval.")


class ScenarioTrial(BaseModel):
    """How a draft did when it was tried once on a temporary range (3.7). Nothing about it is saved."""

    scenario_id: str
    range_id: str = Field(description="The temporary range it ran on (trial-...), removed again when the trial ended.")
    passed: bool = Field(description="Whether every test case passed.")
    test_cases: list[TestCaseResult] = Field(
        description="Each test case's result, in the scenario's order, in the shape a run's test case results have."
    )
    error: str | None = Field(description="Why the temporary range couldn't be started; null when it started.")
    cleanup_status: CleanupStatus = Field(
        description="verified when nothing of the temporary range was left, failed otherwise."
    )
    cleanup_error: str | None = Field(description="What was left behind, or why that couldn't be checked.")


class SavedScenarioDetail(BaseModel):
    """A saved scenario's contents and its approval decision (5.5.5), and where an AI draft came from (3.7)."""

    scenario: Scenario = Field(description="The scenario as saved, in the shape POST /api/scenarios takes.")
    approval: PlanDecision = Field(description="Its approval status and decision, as approve and reject return them.")
    ai: DraftOriginInfo | None = Field(
        default=None,
        description="Where it came from, when Draft with AI made it; null for a scenario a person wrote.",
    )


class ExampleScenario(BaseModel):
    """A scenario the New scenario form can start from (5.5.2): an example file, or an AI catalog template's."""

    example_id: str = Field(
        description="Which example: the file's name without .json for an example file, or the template's "
        "template_id for an AI catalog template.",
        examples=["minimal-baseline"],
    )
    source: Literal["example_file", "ai_template"] = Field(
        description="example_file for a file in data/examples/valid/, ai_template for a scenario in the AI "
        "planner's approved template catalog (data/ai/approved-templates.json)."
    )
    scenario: Scenario = Field(
        description="The example, in the shape POST /api/scenarios takes. It passes the scenario check."
    )
    supported_goals: list[str] | None = Field(
        default=None,
        description="An AI catalog template's goals: the goals POST /api/scenarios/drafts can draft this "
        "template for. Left out for an example file.",
        examples=[["Check the Linux target operating system", "Verify that the target runs Ubuntu 24.04"]],
    )

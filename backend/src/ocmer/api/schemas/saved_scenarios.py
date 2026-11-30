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


class SavedDraft(SavedScenario):
    """An AI draft that was just saved, waiting for a person to approve or reject it (5.5.2)."""

    scenario_id: str = Field(
        description="The draft's ID: the AI's, or with -2, -3... added when a saved scenario already has it."
    )
    scenario_name: str = Field(
        description="The draft's name: the AI's, or with (2), (3)... added when a saved scenario already has it."
    )
    approval_status: ApprovalStatus = Field(
        description="pending_approval: it can't be run until a person approves it on its review page."
    )
    template_id: str = Field(description="The AI catalog template the draft was made from.")
    model: str = Field(description="The Ollama model that drafted it.")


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


class SavedScenarioDetail(BaseModel):
    """A saved scenario's contents and its approval decision (5.5.5)."""

    scenario: Scenario = Field(description="The scenario as saved, in the shape POST /api/scenarios takes.")
    approval: PlanDecision = Field(description="Its approval status and decision, as approve and reject return them.")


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

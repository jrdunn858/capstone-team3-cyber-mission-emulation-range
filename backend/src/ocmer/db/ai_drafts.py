"""Where an AI draft came from (3.7): copied from a template or written by the AI, the goal, the model.

Draft with AI (POST /api/scenarios/drafts) saves a draft with save_scenario (ocmer.db.scenarios), then
records its origin here, in the same transaction, on the plan's row (migration 0010). The scenario's
page and its review page show it, so a reviewer knows whether the commands they're approving came
from an approved template or were written by the AI. A scenario a person wrote has no origin.
"""

from dataclasses import dataclass

import psycopg

from ocmer.db.approvals import PlanNotFound


@dataclass(frozen=True)
class DraftOrigin:
    """How an AI draft was made."""

    mode: str  # template: copied from an approved template (3.2); write: written by the AI (3.7)
    goal: str  # as the operator typed it
    model: str  # the Ollama model that drafted it
    template_id: str | None = None  # the template, for a template draft only


def record_draft_origin(conn: psycopg.Connection, scenario_id: str, origin: DraftOrigin) -> None:
    """Record where a saved draft came from. Raises PlanNotFound when no scenario has this ID."""
    updated = conn.execute(
        """
        UPDATE ocmer.test_plans
        SET ai_draft_mode = %s, ai_goal = %s, ai_model = %s, ai_template_id = %s
        WHERE scenario_key = %s
        RETURNING plan_id
        """,
        (origin.mode, origin.goal, origin.model, origin.template_id, scenario_id),
    ).fetchone()
    if updated is None:
        raise PlanNotFound(f"Scenario {scenario_id} not found")


def get_draft_origin(conn: psycopg.Connection, scenario_id: str) -> DraftOrigin | None:
    """Where a saved scenario came from, or None when a person wrote it or no scenario has this ID."""
    row = conn.execute(
        "SELECT ai_draft_mode, ai_goal, ai_model, ai_template_id FROM ocmer.test_plans WHERE scenario_key = %s",
        (scenario_id,),
    ).fetchone()
    if row is None or row[0] is None:
        return None
    mode, goal, model, template_id = row
    return DraftOrigin(mode=mode, goal=goal, model=model, template_id=template_id)

"""Approve or reject a saved scenario's test plan (5.5.1).

Each scenario is saved as one test plan (ocmer.db.scenarios), and the plan's approval_status
(migration 0005) says whether it can be run:

    a person writes and saves a scenario       approved
    an AI-drafted scenario is saved (2.5.2)     pending_approval -> decide_plan(...) -> approved
                                                                                     or rejected

Only an approved plan can be run: create_run (ocmer.db.runs) refuses the others. A decision is
final for the contents it was made on, so an approved plan never becomes rejected and a rejected
one never gets a run. Updating a saved scenario clears its decision (save_scenario with
update_existing=True), so a plan can't stay approved for contents nobody reviewed, and a rejected
one can't be updated. Epic 3's approval workflow (3.4.1) may add states, such as sending a rejected
draft back for review.
"""

from dataclasses import dataclass
from datetime import datetime

import psycopg

APPROVAL_STATUSES = frozenset({"pending_approval", "approved", "rejected"})
DECISIONS = frozenset({"approved", "rejected"})


class PlanNotFound(LookupError):
    """No saved scenario has this scenario_id."""


class PlanAlreadyDecided(ValueError):
    """The plan was already approved or rejected, the other way."""


@dataclass(frozen=True)
class PlanDecision:
    """A plan's approval status and the decision behind it. decided is True if this call made it."""

    scenario_id: str
    approval_status: str
    decided_by: str | None
    decided_at: datetime | None
    reason: str | None
    decided: bool


def decide_plan(
    conn: psycopg.Connection,
    scenario_id: str,
    decision: str,
    decided_by: str,
    reason: str | None = None,
) -> PlanDecision:
    """Approve or reject a plan that is waiting for approval, and record who decided, when and why.

    decision is "approved" or "rejected", and a rejection needs a reason. Asking for the decision the
    plan already has returns it as first recorded, with decided False, so a repeated click changes
    nothing. Raises PlanNotFound for an unknown scenario, and PlanAlreadyDecided if the plan was
    decided the other way.
    """
    if decision not in DECISIONS:
        raise ValueError(f"decision must be one of {sorted(DECISIONS)}, not {decision!r}")
    if decision == "rejected" and not reason:
        raise ValueError("A rejection needs a reason")
    with conn.transaction():
        # Only a plan that is still waiting changes, so if two people decide at once, the second
        # waits for the first and then sees its decision. clock_timestamp() is when this statement
        # ran; now() would be when the transaction began.
        row = conn.execute(
            """
            UPDATE ocmer.test_plans
            SET approval_status = %s, approval_decided_by = %s,
                approval_decided_at = clock_timestamp(), approval_reason = %s
            WHERE scenario_key = %s AND approval_status = 'pending_approval'
            RETURNING approval_status, approval_decided_by, approval_decided_at, approval_reason
            """,
            (decision, decided_by, reason, scenario_id),
        ).fetchone()
        if row is not None:
            return PlanDecision(scenario_id, *row, decided=True)
        current = get_plan_decision(conn, scenario_id)
    if current is None:
        raise PlanNotFound(f"Scenario {scenario_id} not found")
    if current.approval_status != decision:
        raise PlanAlreadyDecided(
            f"Scenario {scenario_id} is {current.approval_status}; only a scenario waiting for approval can be {decision}"
        )
    return current


def get_plan_decision(conn: psycopg.Connection, scenario_id: str) -> PlanDecision | None:
    """A saved scenario's approval status and the decision behind it, or None if no scenario has this ID.

    Looks the scenario up by its scenario_id only, never by name. decided is always False, since
    nothing is decided here. Used by decide_plan and to read a scenario (5.5.5).
    """
    row = conn.execute(
        """
        SELECT approval_status, approval_decided_by, approval_decided_at, approval_reason
        FROM ocmer.test_plans
        WHERE scenario_key = %s
        """,
        (scenario_id,),
    ).fetchone()
    return None if row is None else PlanDecision(scenario_id, *row, decided=False)


def count_plans_by_approval(conn: psycopg.Connection) -> dict[str, int]:
    """How many saved scenarios have each approval status, with 0 for a status none has (5.11.3)."""
    rows = conn.execute("SELECT approval_status, count(*) FROM ocmer.test_plans GROUP BY approval_status").fetchall()
    return {**dict.fromkeys(APPROVAL_STATUSES, 0), **dict(rows)}

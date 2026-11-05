"""Response schemas for the dashboard API's range endpoints (5.11.1).

A range is a target environment in the lifecycle (1.2, ocmer.services.range_lifecycle). A run's
environment is the range whose range_id is the run's run_id; any other range was made by hand, for
example with create_range.py. See "Ranges" in docs/api/dashboard-api.md.
"""

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, Field

from ocmer.api.schemas.runs import RunStatus


class RangeStatus(StrEnum):
    """A range's overall state, as the lifecycle reports it."""

    RUNNING = "running"  # Every container is running.
    CREATED = "created"  # Every container is created and has never started.
    STOPPED = "stopped"  # Every container is stopped, or created.
    PARTIAL = "partial"  # Container states are mixed, or the network is there without containers.
    MISSING = "missing"  # In the range registry, but its containers and network are gone.


class RangeSummary(BaseModel):
    """One range as shown in the System page's table."""

    range_id: str
    status: RangeStatus
    container_count: int = Field(ge=0)
    profile: str = Field(description='Target profile from the range registry; "unknown" for a range not in it.')
    run_id: str | None = Field(description="The run this range belongs to; null if no run has this ID.")
    run_status: RunStatus | None = Field(description="That run's status; null if no run has this ID.")
    flag: str | None = Field(description="Why this range needs attention; null if it doesn't.")


class RangeContainer(BaseModel):
    name: str
    status: str = Field(description="running, stopped, or Docker's own word for any other state, e.g. created.")


class RangeNetwork(BaseModel):
    name: str
    exists: bool


class RangeDetail(RangeSummary):
    """One range with its resources.

    The times come from the range registry, so they're null for a range not in it. A null measurement
    means the range isn't running or couldn't be measured, not zero.
    """

    created_at: datetime | None
    last_started_at: datetime | None
    last_stopped_at: datetime | None
    containers: list[RangeContainer]
    network: RangeNetwork
    cpu_percent: float | None = Field(
        ge=0,
        description=(
            "Current CPU use, as Docker reports it: percent of one CPU core, added up across the range's "
            "containers, so it can exceed 100."
        ),
    )
    memory_mb: float | None = Field(
        ge=0, description="Current memory use in MB, added up across the range's containers."
    )

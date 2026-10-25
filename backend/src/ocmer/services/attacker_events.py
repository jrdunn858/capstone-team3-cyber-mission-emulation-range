
"""Define and validate attacker events for the Evaluation Framework."""

from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
)

from ocmer.api.schemas.runs import AttackerEvent


class AttackerAction(StrEnum):
    """Supported attacker actions during test execution."""

    EXPLOIT_ATTEMPT = "exploit_attempt"
    COMMAND_EXECUTION = "command_execution"
    NETWORK_CONNECTION = "network_connection"
    FILE_READ = "file_read"
    FILE_WRITE = "file_write"
    CREDENTIAL_ACCESS = "credential_access"
    PRIVILEGE_ESCALATION = "privilege_escalation"
    PERSISTENCE_ATTEMPT = "persistence_attempt"
    DATA_TRANSFER = "data_transfer"


class AttackerEventInput(BaseModel):
    """Validate attacker activity before it is recorded."""

    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
    )

    source: Literal["attacker_execution"]

    run_id: str = Field(min_length=1)
    timestamp: AwareDatetime
    action: AttackerAction

    test_case_id: str | None = Field(default=None, min_length=1)
    detail: str | None = None

    def to_api_event(self) -> AttackerEvent:
        """Convert to the existing dashboard event schema."""

        return AttackerEvent(
            run_id=self.run_id,
            timestamp=self.timestamp,
            action=self.action.value,
            test_case_id=self.test_case_id,
            detail=self.detail,
        )

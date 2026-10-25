
"""Generate timestamped events for attacker actions during test runs."""

from datetime import datetime, timezone

from ocmer.api.schemas.runs import AttackerEvent
from ocmer.services.attacker_events import AttackerEventInput


_AUTO_TIMESTAMP = object()


class AttackerEventRecorder:
    """Create and retain validated events for a specific run."""

    def __init__(self, run_id: str):
        self.run_id = run_id
        self.events: list[AttackerEvent] = []

    def record_action(
        self,
        action: str,
        *,
        source: str,
        test_case_id: str | None = None,
        detail: str | None = None,
        timestamp: object = _AUTO_TIMESTAMP,
    ) -> AttackerEvent:
        """
        Record an attacker action.

        A timestamp is generated automatically when not provided.
        Invalid actions are rejected without modifying the event log.
        """

        if timestamp is _AUTO_TIMESTAMP:
            timestamp = datetime.now(timezone.utc)

        # Validate the event using the schema from 4.3.1.
        validated = AttackerEventInput.model_validate({
            "source": source,
            "run_id": self.run_id,
            "timestamp": timestamp,
            "action": action,
            "test_case_id": test_case_id,
            "detail": detail,
        })

        # Convert to the existing dashboard event structure.
        event = validated.to_api_event()

        # Only append after validation succeeds.
        self.events.append(event)

        return event

"""Generate validated attacker events and optionally persist them per run."""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from pydantic import ValidationError

from ocmer.api.schemas.runs import AttackerEvent
from ocmer.services.attacker_event_log import AttackerEventLog
from ocmer.services.attacker_events import AttackerEventInput


LOGGER = logging.getLogger(__name__)
_AUTO_TIMESTAMP = object()


class AttackerEventRecorder:
    """Generate events for one run, with optional JSONL persistence."""

    def __init__(
        self,
        run_id: str,
        *,
        event_log: AttackerEventLog | None = None,
    ) -> None:
        if event_log is not None and event_log.run_id != run_id:
            raise ValueError(
                "Recorder run_id does not match event log run_id."
            )

        self.run_id = run_id
        self.event_log = event_log
        self.events: list[AttackerEvent] = []
        self.logging_failures = 0
        self.rejected_events = 0

    def _validate_action(
        self,
        action: str,
        *,
        source: str,
        test_case_id: str | None,
        detail: str | None,
        timestamp: object,
    ) -> AttackerEventInput:
        if timestamp is _AUTO_TIMESTAMP:
            timestamp = datetime.now(timezone.utc)

        return AttackerEventInput.model_validate({
            "source": source,
            "run_id": self.run_id,
            "timestamp": timestamp,
            "action": action,
            "test_case_id": test_case_id,
            "detail": detail,
        })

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
        Record a validated attacker event.

        Validation errors and storage failures are raised.
        This preserves the behavior from tasks 4.4.2 and 4.4.3.
        """
        validated = self._validate_action(
            action,
            source=source,
            test_case_id=test_case_id,
            detail=detail,
            timestamp=timestamp,
        )

        event = validated.to_api_event()

        if self.event_log is not None:
            self.event_log.append(validated)

        self.events.append(event)
        return event

    def record_action_safely(
        self,
        action: str,
        *,
        source: str,
        test_case_id: str | None = None,
        detail: str | None = None,
        timestamp: object = _AUTO_TIMESTAMP,
    ) -> AttackerEvent | None:
        """
        Record an attacker event without allowing a logging problem
        to terminate test execution.

        Returns:
            AttackerEvent if successfully recorded.
            None if the event was rejected or could not be saved.

        Invalid attacker actions and timestamps never become valid
        events: they are counted in rejected_events and logged. A failed
        write is counted in logging_failures and logged.
        """
        # Validate before handling logging failures.
        # Invalid events must never be treated as valid events.
        try:
            validated = self._validate_action(
                action,
                source=source,
                test_case_id=test_case_id,
                detail=detail,
                timestamp=timestamp,
            )

        except ValidationError as error:
            self.rejected_events += 1

            LOGGER.warning(
                "Rejected attacker event for run %s (action %r, "
                "invalid: %s); test execution may continue",
                self.run_id,
                action,
                ", ".join(
                    str(problem["loc"][0])
                    for problem in error.errors()
                    if problem["loc"]
                ),
            )

            return None

        event = validated.to_api_event()

        if self.event_log is not None:
            try:
                self.event_log.append(validated)

            except (OSError, ValueError):
                # Examples:
                # - Permission denied
                # - Disk unavailable
                # - Invalid or unsafe log path
                self.logging_failures += 1

                LOGGER.exception(
                    "Attacker event log write failed for run %s "
                    "(test case %s, action %s at %s); "
                    "test execution may continue",
                    self.run_id,
                    test_case_id,
                    validated.action.value,
                    validated.timestamp.isoformat(),
                )

                # Do not mark an event as successfully recorded
                # if it could not be persisted.
                return None

        self.events.append(event)
        return event
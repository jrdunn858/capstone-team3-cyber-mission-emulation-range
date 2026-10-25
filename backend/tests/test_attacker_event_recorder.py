
"""Unit tests for attacker event generation."""

import unittest
from datetime import datetime, timedelta, timezone

from pydantic import ValidationError

from ocmer.services.attacker_event_recorder import AttackerEventRecorder


class TestAttackerEventRecorder(unittest.TestCase):

    def setUp(self):
        self.recorder = AttackerEventRecorder("RUN-001")

    def record(self, action="command_execution", **kwargs):
        return self.recorder.record_action(
            action,
            source="attacker_execution",
            **kwargs,
        )

    def test_supported_action_produces_timestamped_event(self):
        before = datetime.now(timezone.utc)

        event = self.record(test_case_id="TC-001")

        after = datetime.now(timezone.utc)

        self.assertEqual(event.run_id, "RUN-001")
        self.assertEqual(event.action, "command_execution")
        self.assertTrue(before <= event.timestamp <= after)
        self.assertEqual(len(self.recorder.events), 1)

    def test_multiple_actions_have_separate_timestamps(self):
        first_time = datetime(
            2026, 10, 25, 12, 0, tzinfo=timezone.utc
        )
        second_time = first_time + timedelta(seconds=5)

        self.record(
            "command_execution",
            timestamp=first_time,
        )

        self.record(
            "file_read",
            timestamp=second_time,
        )

        self.assertEqual(len(self.recorder.events), 2)

        self.assertEqual(
            [event.timestamp for event in self.recorder.events],
            [first_time, second_time],
        )

        self.assertEqual(
            [event.action for event in self.recorder.events],
            ["command_execution", "file_read"],
        )

    def test_optional_test_case_id(self):
        event = self.record()

        self.assertIsNone(event.test_case_id)

    def test_unsupported_action_rejected(self):
        with self.assertRaises(ValidationError):
            self.record("system_reboot")

        self.assertEqual(self.recorder.events, [])

    def test_malformed_action_rejected(self):
        with self.assertRaises(ValidationError):
            self.record("")

        self.assertEqual(self.recorder.events, [])

    def test_explicit_missing_timestamp_rejected(self):
        with self.assertRaises(ValidationError):
            self.record(timestamp=None)

        self.assertEqual(self.recorder.events, [])

    def test_timestamp_without_timezone_rejected(self):
        invalid_time = datetime(2026, 10, 25, 12, 0)

        with self.assertRaises(ValidationError):
            self.record(timestamp=invalid_time)

        self.assertEqual(self.recorder.events, [])

    def test_malformed_timestamp_rejected(self):
        with self.assertRaises(ValidationError):
            self.record(timestamp="not-a-timestamp")

        self.assertEqual(self.recorder.events, [])

    def test_unrelated_system_activity_rejected(self):
        with self.assertRaises(ValidationError):
            self.recorder.record_action(
                "command_execution",
                source="system",
            )

        self.assertEqual(self.recorder.events, [])

    def test_invalid_run_id_rejected(self):
        invalid_recorder = AttackerEventRecorder(" ")

        with self.assertRaises(ValidationError):
            invalid_recorder.record_action(
                "command_execution",
                source="attacker_execution",
            )

        self.assertEqual(invalid_recorder.events, [])

    def test_rejected_action_does_not_change_previous_log(self):
        valid_event = self.record()

        with self.assertRaises(ValidationError):
            self.record("not_supported")

        self.assertEqual(
            self.recorder.events,
            [valid_event],
        )


if __name__ == "__main__":
    unittest.main()

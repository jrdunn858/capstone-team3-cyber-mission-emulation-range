
"""Unit tests for attacker event definitions."""

import unittest

from pydantic import ValidationError

from ocmer.services.attacker_events import AttackerEventInput


class TestAttackerEvents(unittest.TestCase):

    def setUp(self):
        self.event = {
            "source": "attacker_execution",
            "run_id": "RUN-001",
            "test_case_id": "TC-001",
            "timestamp": "2026-10-25T14:30:00Z",
            "action": "command_execution",
            "detail": "Executed a command during the test",
        }

    def test_valid_event(self):
        event = AttackerEventInput.model_validate(self.event)

        self.assertEqual(event.run_id, "RUN-001")
        self.assertEqual(event.action.value, "command_execution")
        self.assertIsNotNone(event.timestamp)

    def test_optional_test_case_id(self):
        data = self.event.copy()
        del data["test_case_id"]

        event = AttackerEventInput.model_validate(data)

        self.assertIsNone(event.test_case_id)

    def test_dashboard_schema_conversion(self):
        event = AttackerEventInput.model_validate(self.event)
        result = event.to_api_event()

        self.assertEqual(result.run_id, "RUN-001")
        self.assertEqual(result.test_case_id, "TC-001")
        self.assertEqual(result.action, "command_execution")

    def test_missing_run_id_rejected(self):
        data = self.event.copy()
        del data["run_id"]

        with self.assertRaises(ValidationError):
            AttackerEventInput.model_validate(data)

    def test_blank_run_id_rejected(self):
        data = self.event.copy()
        data["run_id"] = " "

        with self.assertRaises(ValidationError):
            AttackerEventInput.model_validate(data)

    def test_missing_timestamp_rejected(self):
        data = self.event.copy()
        del data["timestamp"]

        with self.assertRaises(ValidationError):
            AttackerEventInput.model_validate(data)

    def test_missing_action_rejected(self):
        data = self.event.copy()
        del data["action"]

        with self.assertRaises(ValidationError):
            AttackerEventInput.model_validate(data)

    def test_unknown_action_rejected(self):
        data = self.event.copy()
        data["action"] = "unknown_action"

        with self.assertRaises(ValidationError):
            AttackerEventInput.model_validate(data)

    def test_system_activity_rejected(self):
        data = self.event.copy()
        data["source"] = "system"

        with self.assertRaises(ValidationError):
            AttackerEventInput.model_validate(data)

    def test_missing_source_rejected(self):
        data = self.event.copy()
        del data["source"]

        with self.assertRaises(ValidationError):
            AttackerEventInput.model_validate(data)

    def test_blank_test_case_id_rejected(self):
        data = self.event.copy()
        data["test_case_id"] = ""

        with self.assertRaises(ValidationError):
            AttackerEventInput.model_validate(data)

    def test_timestamp_without_timezone_rejected(self):
        data = self.event.copy()
        data["timestamp"] = "2026-10-25T14:30:00"

        with self.assertRaises(ValidationError):
            AttackerEventInput.model_validate(data)


if __name__ == "__main__":
    unittest.main()

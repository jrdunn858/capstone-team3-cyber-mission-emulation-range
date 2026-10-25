
# Attacker Event Definitions

## Purpose

Attacker events record actions performed during test execution.
They help the Evaluation Framework track what happened during
a run and associate actions with individual test cases.

## Supported Actions

- exploit_attempt: Attempt to exploit a vulnerability.
- command_execution: Execute a command during a test.
- network_connection: Initiate a network connection.
- file_read: Access or read a file.
- file_write: Create or modify a file.
- credential_access: Attempt to access credentials.
- privilege_escalation: Attempt to gain additional privileges.
- persistence_attempt: Attempt to establish persistence.
- data_transfer: Transfer data during an attack simulation.

Recording an action does not mean it was successful.

## Required Fields

- source: Must be "attacker_execution".
- run_id: Identifies the associated test run.
- timestamp: Time the action occurred, including timezone.
- action: One of the supported attacker action types.

## Optional Fields

- test_case_id: Identifies the test case when applicable.
- detail: Additional description of the action.

## Validation Rules

- Missing required fields are rejected.
- Run IDs cannot be empty.
- Test case IDs cannot be empty when provided.
- Unsupported action types are rejected.
- Timestamps must contain timezone information.
- System logs and unrelated activity are not automatically
  classified as attacker events.

## Future Integration

The Testing Center will eventually emit attacker events
during actual test execution.

Later tasks will implement event recording, persistent
storage, retrieval, and association with real run records.

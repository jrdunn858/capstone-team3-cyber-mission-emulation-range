"""Example requests and responses shown in /docs."""

RUN_SUMMARY_FAILED = {
    "run_id": "run-20261005-0007",
    "scenario_id": "scn-ssh-weak-creds",
    "scenario_name": "SSH weak credentials",
    "target_template": "linux-basic",
    "status": "failed",
    "started_at": "2026-10-05T14:02:11Z",
    "ended_at": "2026-10-05T14:05:47Z",
    "duration_seconds": 216.0,
}

RUN_SUMMARY_RUNNING = {
    "run_id": "run-20261005-0008",
    "scenario_id": "scn-ssh-weak-creds",
    "scenario_name": "SSH weak credentials",
    "target_template": "linux-hardened",
    "status": "running",
    "started_at": "2026-10-05T14:10:03Z",
    "ended_at": None,
    "duration_seconds": 42.5,
}

RUN_SUMMARY_PENDING = {
    "run_id": "run-20261005-141530-123456",
    "scenario_id": "scn-ssh-weak-creds",
    "scenario_name": "SSH weak credentials",
    "target_template": "linux-basic",
    "status": "pending",
    "started_at": None,
    "ended_at": None,
    "duration_seconds": None,
}

RUN_LIST = [RUN_SUMMARY_RUNNING, RUN_SUMMARY_FAILED]

# Running a scenario with other settings (5.8.3), and with several to compare them (5.8.4). The
# settings can include another target type from the catalog (1.8.1).
RUN_SETTINGS = {"profile": "lab", "replicas": 2}

RUN_SETTINGS_TARGET_TYPE = {"target_template": "linux-ssh", "profile": "lab"}

RUNS_TO_COMPARE_REQUEST = {"settings": [{"profile": "baseline"}, {"profile": "lab"}]}

RUNS_TO_COMPARE_TARGET_TYPES = {"settings": [{"target_template": "linux-basic"}, {"target_template": "linux-ssh"}]}

RUNS_TO_COMPARE = {
    "runs": [
        RUN_SUMMARY_PENDING,
        {**RUN_SUMMARY_PENDING, "run_id": "run-20261005-141530-234567"},
    ]
}

SAME_ENVIRONMENT_TWICE = {
    "detail": (
        "Settings 1 and 2 give the same environment (linux-basic, the default profile with 1 target), so nothing "
        "was run. Choose settings that differ."
    )
}

RUN_DETAIL = {
    **RUN_SUMMARY_FAILED,
    "environment_config": {"os_version": "ubuntu-22.04", "ssh_password_auth": "no", "fail2ban": "enabled"},
    "peak_cpu_percent": 37.5,
    "peak_memory_mb": 412.0,
    "cleanup_status": "verified",
    "cleanup_error": None,
    "killed_by": None,
    "killed_at": None,
    "kill_reason": None,
    "error_reason": None,
    "test_cases": [
        {
            "test_case_id": "tc-01",
            "action": "Connect to the target on port 22",
            "expected_outcome": "Port 22 accepts connections",
            "actual_outcome": "Port 22 accepted a connection",
            "result": "pass",
            "duration_seconds": 1.2,
            "steps": [
                {
                    "number": 1,
                    "command": "nc -z -w 3 linux-target 22",
                    "run_in": "tool",
                    "result": "pass",
                    "container": "ocmer-run-20261005-0007-tool-1",
                    "exit_code": 0,
                    "duration_seconds": 1.2,
                    "summary": "Passed: ended with exit code 0, as expected (1.2 s).",
                    "output": None,
                    "errors": None,
                }
            ],
        },
        {
            "test_case_id": "tc-02",
            "action": "Log in over SSH as admin with the default password",
            "expected_outcome": "Authenticated shell obtained",
            "actual_outcome": "Authentication rejected",
            "result": "fail",
            "duration_seconds": 30.4,
            "steps": [
                {
                    "number": 1,
                    "command": "sshpass -p admin ssh -o StrictHostKeyChecking=no admin@linux-target true",
                    "run_in": "tool",
                    "result": "fail",
                    "container": "ocmer-run-20261005-0007-tool-1",
                    "exit_code": 5,
                    "duration_seconds": 30.4,
                    "summary": "Failed: ended with exit code 5, expected 0 (30.4 s).",
                    "output": None,
                    "errors": "Permission denied, please try again.",
                },
                {
                    "number": 2,
                    "command": "sshpass -p admin ssh admin@linux-target id",
                    "run_in": "tool",
                    "result": "not_run",
                    "container": None,
                    "exit_code": None,
                    "duration_seconds": None,
                    "summary": None,
                    "output": None,
                    "errors": None,
                },
            ],
        },
    ],
}

RUN_EVENTS = [
    {
        "timestamp": "2026-10-05T14:02:12Z",
        "run_id": "run-20261005-0007",
        "test_case_id": "tc-01",
        "action": "network_connection",
        "detail": "Connected to 10.10.0.5 port 22",
    },
    {
        "timestamp": "2026-10-05T14:02:40Z",
        "run_id": "run-20261005-0007",
        "test_case_id": "tc-02",
        "action": "credential_access",
        "detail": "Tried signing in as admin",
    },
]

KILL_REQUEST = {"reason": "Target CPU pinned at 100%", "requested_by": "operator"}

KILL_ACCEPTED = {
    "run_id": "run-20261005-0008",
    "status": "killed",
    "killed_by": "operator",
    "killed_at": "2026-10-05T14:11:00Z",
    "kill_reason": "Target CPU pinned at 100%",
}

KILL_UNAVAILABLE = {
    "detail": (
        "The run's environment couldn't be reached, so the run wasn't stopped. "
        "Check that Docker is running, then try again."
    )
}

RUN_NOT_FOUND = {"detail": "Run run-unknown not found"}

DATABASE_UNAVAILABLE = {"detail": "The database is not reachable."}

RUN_NOT_ACTIVE = {"detail": "Run run-20261005-0007 is failed; only pending or running runs can be killed"}

FOOTPRINT_NOT_SAVED = {"detail": "No attack footprint is saved for run run-20261005-0007 yet"}

FOOTPRINT_UNREADABLE = {
    "detail": "The attack footprint saved for run run-20261005-0007 can't be read; generate it again."
}

RUN_NOT_ENDED = {"detail": "Run run-20261005-0008 has not finished (status=running)"}

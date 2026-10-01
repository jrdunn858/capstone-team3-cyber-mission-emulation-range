"""Example responses shown in /docs. Tests validate each one against its model."""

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

RUN_LIST = {"runs": [RUN_SUMMARY_RUNNING, RUN_SUMMARY_FAILED]}

RUN_DETAIL = {
    **RUN_SUMMARY_FAILED,
    "test_cases": [
        {
            "test_case_id": "tc-01",
            "name": "SSH service reachable",
            "expected_outcome": "Port 22 accepts connections",
            "actual_outcome": "Port 22 accepted a connection",
            "result": "pass",
            "duration_seconds": 1.2,
        },
        {
            "test_case_id": "tc-02",
            "name": "Login with default credentials",
            "expected_outcome": "Authenticated shell obtained",
            "actual_outcome": "Authentication rejected",
            "result": "fail",
            "duration_seconds": 30.4,
        },
    ],
    "metrics": {
        "duration_seconds": 216.0,
        "peak_cpu_percent": 37.5,
        "peak_memory_mb": 412.0,
        "cleanup": {"status": "verified", "leftover_resources": [], "error": None},
    },
    "termination": None,
}

RUN_EVENTS = {
    "run_id": "run-20261005-0007",
    "events": [
        {
            "timestamp": "2026-10-05T14:02:12Z",
            "run_id": "run-20261005-0007",
            "test_case_id": "tc-01",
            "action": "port_scan",
            "detail": "Scanned 10.10.0.5 ports 1-1024",
        },
        {
            "timestamp": "2026-10-05T14:02:40Z",
            "run_id": "run-20261005-0007",
            "test_case_id": "tc-02",
            "action": "ssh_login_attempt",
            "detail": "user=admin",
        },
    ],
}

KILL_REQUEST = {"reason": "Target CPU pinned at 100%", "requested_by": "operator"}

KILL_ACCEPTED = {
    "run_id": "run-20261005-0008",
    "status": "running",
    "termination": {
        "requested_by": "operator",
        "requested_at": "2026-10-05T14:11:00Z",
        "reason": "Target CPU pinned at 100%",
    },
}

RUN_NOT_FOUND = {"detail": "Run run-unknown not found"}

RUN_NOT_ACTIVE = {"detail": "Run run-20261005-0007 is failed; only pending or running runs can be killed"}

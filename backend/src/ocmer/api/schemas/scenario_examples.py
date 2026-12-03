"""Example requests and responses for the scenario endpoints (5.5.1, 5.5.2, 5.5.5), shown in /docs."""

# The start of data/scenario.schema.json. GET /api/scenarios/schema answers the whole file, with the
# target templates saving accepts listed under target_template (enum, and default when there's only
# one); it's shortened here so this example, and docs/api/openapi.json, don't change whenever the
# format does.
SCENARIO_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": "OCMER Scenario",
    "type": "object",
    "additionalProperties": False,
    "required": [
        "scenario_format_version",
        "scenario_id",
        "scenario_name",
        "target_template",
        "vulnerability",
        "environment_config",
        "test_cases",
    ],
    "properties": {
        "scenario_format_version": {"type": "string", "const": "1.0"},
        "scenario_id": {
            "type": "string",
            "minLength": 1,
            "maxLength": 93,
            "pattern": "^[A-Za-z0-9][A-Za-z0-9._-]*$",
            "description": "Stable identifier for the scenario.",
        },
        "target_template": {
            "type": "string",
            "minLength": 1,
            "pattern": "\\S",
            "description": "Target template ID from the environment-template catalog.",
            "enum": ["linux-basic"],
            "default": "linux-basic",
        },
    },
}

SCHEMA_UNAVAILABLE = {"detail": "The scenario format is missing from the server"}

# The start of GET /api/scenarios/examples: one example file and one AI catalog template.
EXAMPLE_SCENARIOS = [
    {
        "example_id": "minimal-baseline",
        "source": "example_file",
        "scenario": {
            "scenario_format_version": "1.0",
            "scenario_id": "scn-linux-minimal-check",
            "scenario_name": "Minimal Linux target check without optional fields",
            "target_template": "linux-basic",
            "vulnerability": {"name": "Baseline connectivity verification", "version": "1.0"},
            "environment_config": {},
            "test_cases": [
                {
                    "test_case_id": "tc-01",
                    "action": "Verify that the target container responds to a local health check.",
                    "expected_outcome": "The target container responds with status OK.",
                }
            ],
        },
    },
    {
        "example_id": "linux-basic-os-check",
        "source": "ai_template",
        "scenario": {
            "scenario_format_version": "1.0",
            "scenario_id": "scn-linux-basic-os-check",
            "scenario_name": "Linux target operating system check",
            "description": "Verify the operating system provided by the linux-basic target image.",
            "target_template": "linux-basic",
            "vulnerability": {
                "id": "OCMER-BASELINE-001",
                "name": "Operating system baseline verification",
                "version": "1.0",
            },
            "environment_config": {},
            "test_cases": [
                {
                    "test_case_id": "tc-01",
                    "action": "Read ID and VERSION_ID from /etc/os-release inside the target container.",
                    "expected_outcome": "ID is ubuntu and VERSION_ID is 24.04.",
                    "steps": [
                        {
                            "action_type": "CLI_COMMAND",
                            "command": "cat /etc/os-release",
                            "expected_exit_code": 0,
                            "expected_output": "Ubuntu 24.04",
                        }
                    ],
                }
            ],
        },
        "supported_goals": ["Check the Linux target operating system", "Verify that the target runs Ubuntu 24.04"],
    },
]

# POST /api/scenarios/drafts (5.5.2): a goal from an AI template's supported_goals, and the draft it
# saved. The AI kept its template's ID and name, which a saved scenario already had, so -2 and (2)
# were added.
DRAFT_REQUEST = {"goal": "Verify that the target runs Ubuntu 24.04"}

SAVED_DRAFT = {
    "scenario_id": "scn-linux-basic-os-check-2",
    "scenario_name": "Linux target operating system check (2)",
    "approval_status": "pending_approval",
    "mode": "template",
    "template_id": "linux-basic-os-check",
    "model": "llama3.2:3b",
}

# A goal in the operator's own words, for the AI to write the test cases and steps for (3.7), and the
# draft it saved. Its ID comes from the name the AI gave it.
DRAFT_WRITE_REQUEST = {
    "goal": "Check that the lab profile's configuration names the lab hostname",
    "mode": "write",
}

SAVED_WRITTEN_DRAFT = {
    "scenario_id": "scn-lab-hostname-check",
    "scenario_name": "Lab hostname check",
    "approval_status": "pending_approval",
    "mode": "write",
    "template_id": None,
    "model": "llama3.2:3b",
}

# The AI planner's own answers (POST /api/ollama/scenario, Epic 3), which drafting passes on as they are.
DRAFT_UNSUPPORTED_GOAL = {"detail": "The goal is not supported by the available scenario templates."}
# The AI's answer when it writes the draft itself and says the target can't check the goal (3.7).
DRAFT_REFUSED = {
    "detail": "The AI says this target can't check the goal: The target has no SSH server and can't install "
    "one, so no command here can check how it's configured."
}
DRAFT_POLICY_UNAVAILABLE = {"detail": "The AI's authoring policy could not be loaded."}
DRAFT_UNUSABLE = {"detail": "Ollama returned an invalid scenario response structure."}
DRAFT_AI_UNREACHABLE = {"detail": "Could not reach Ollama. Start the Ollama service and check OCMER_OLLAMA_BASE_URL."}
DRAFT_TIMEOUT = {
    "detail": "Ollama took too long to generate a response. Try a shorter prompt or increase "
    "OCMER_OLLAMA_GENERATION_TIMEOUT_SECONDS."
}

SCENARIO = {
    "scenario_format_version": "1.0",
    "scenario_id": "scn-ssh-password-auth-check",
    "scenario_name": "SSH password authentication configuration check",
    "target_template": "linux-basic",
    "vulnerability": {"id": "OCMER-SSH-001", "name": "SSH password authentication enabled", "version": "1.0"},
    "environment_config": {"os_version": "ubuntu-22.04", "ssh_password_auth": "yes"},
    "test_cases": [
        {
            "test_case_id": "tc-01",
            "action": "Read the SSH password-authentication setting from the target configuration.",
            "expected_outcome": "The setting is enabled.",
        }
    ],
}

# A scenario whose test cases have steps (2.6.1): the commands that check each one, how to tell they
# passed, and the profile and replicas a run starts with. The second step passes when the file is
# missing, since test -e exits with 1 then.
SCENARIO_WITH_STEPS = {
    "scenario_format_version": "1.0",
    "scenario_id": "scn-lab-profile-check",
    "scenario_name": "Lab profile check",
    "target_template": "linux-basic",
    "vulnerability": {"name": "Target configuration audit", "version": "1.0"},
    "environment_config": {"profile": "lab", "replicas": "1"},
    "test_cases": [
        {
            "test_case_id": "tc-profile",
            "action": "Read the profile from the target's configuration file.",
            "expected_outcome": "The target has the lab configuration.",
            "steps": [
                {
                    "action_type": "CLI_COMMAND",
                    "command": "cat /etc/ocmer/config/target.conf",
                    "expected_exit_code": 0,
                    "expected_output": "profile=lab",
                    "timeout_seconds": 10,
                }
            ],
        },
        {
            "test_case_id": "tc-no-ssh-key",
            "action": "Check that root has no SSH private key.",
            "expected_outcome": "/root/.ssh/id_rsa doesn't exist.",
            "steps": [{"action_type": "CLI_COMMAND", "command": "test -e /root/.ssh/id_rsa", "expected_exit_code": 1}],
        },
    ],
}

SAVED_SCENARIO = {
    "scenario_id": "scn-ssh-password-auth-check",
    "scenario_name": "SSH password authentication configuration check",
    "approval_status": "approved",
}

APPROVAL_COUNTS = {"approved": 3, "pending_approval": 1, "rejected": 0}

SCENARIO_INVALID = {
    "detail": (
        "Scenario validation failed (2 error(s)): target_template: Field required; "
        "test_cases[0].action: String should have at least 1 character"
    ),
    "errors": [
        {"path": "target_template", "message": "Field required", "type": "missing"},
        {
            "path": "test_cases[0].action",
            "message": "String should have at least 1 character",
            "type": "string_too_short",
        },
    ],
}

SCENARIO_EXISTS = {"detail": "Scenario 'scn-ssh-password-auth-check' is already saved"}

SCENARIO_NOT_FOUND = {"detail": "Scenario scn-unknown not found"}

APPROVE_REQUEST = {"decided_by": "operator", "reason": "Test cases reviewed"}

REJECT_REQUEST = {"decided_by": "operator", "reason": "Test case tc-02 is out of scope"}

PLAN_APPROVED = {
    "scenario_id": "scn-ai-draft-0001",
    "approval_status": "approved",
    "decided_by": "operator",
    "decided_at": "2026-11-01T15:04:05Z",
    "reason": "Test cases reviewed",
}

PLAN_REJECTED = {
    "scenario_id": "scn-ai-draft-0001",
    "approval_status": "rejected",
    "decided_by": "operator",
    "decided_at": "2026-11-01T15:04:05Z",
    "reason": "Test case tc-02 is out of scope",
}

ALREADY_REJECTED = {
    "detail": "Scenario scn-ai-draft-0001 is rejected; only a scenario waiting for approval can be approved"
}

ALREADY_APPROVED = {
    "detail": "Scenario scn-ai-draft-0001 is approved; only a scenario waiting for approval can be rejected"
}

SCENARIO_LIST = [
    {
        "scenario_id": "scn-ssh-password-auth-check",
        "scenario_name": "SSH password authentication configuration check",
        "target_template": "linux-basic",
        "approval_status": "approved",
        "run_count": 2,
    },
    {
        "scenario_id": "scn-ai-draft-0001",
        "scenario_name": "Linux OS release check",
        "target_template": "linux-basic",
        "approval_status": "pending_approval",
        "run_count": 0,
    },
]

# A scenario a person wrote and saved: approved without a review, so it has no decision.
SCENARIO_DETAIL = {
    "scenario": SCENARIO,
    "approval": {
        "scenario_id": "scn-ssh-password-auth-check",
        "approval_status": "approved",
        "decided_by": None,
        "decided_at": None,
        "reason": None,
    },
    "ai": None,
}

# A draft the AI wrote itself (3.7), waiting for review: where it came from, and what to look at.
WRITTEN_DRAFT_DETAIL = {
    "scenario": {
        "scenario_format_version": "1.0",
        "scenario_id": "scn-lab-hostname-check",
        "scenario_name": "Lab hostname check",
        "target_template": "linux-basic",
        "vulnerability": {"name": "Target configuration audit", "version": "1.0"},
        "environment_config": {"profile": "lab", "replicas": "1"},
        "test_cases": [
            {
                "test_case_id": "tc-lab-hostname",
                "action": "Read the target's configuration file.",
                "expected_outcome": "It names the lab hostname.",
                "steps": [
                    {
                        "action_type": "CLI_COMMAND",
                        "command": "cat /etc/ocmer/config/target.conf",
                        "expected_exit_code": 0,
                        "timeout_seconds": 10,
                    }
                ],
            }
        ],
    },
    "approval": {
        "scenario_id": "scn-lab-hostname-check",
        "approval_status": "pending_approval",
        "decided_by": None,
        "decided_at": None,
        "reason": None,
    },
    "ai": {
        "mode": "write",
        "goal": "Check that the lab profile's configuration names the lab hostname",
        "model": "llama3.2:3b",
        "template_id": None,
        "flags": [
            {
                "test_case_id": "tc-lab-hostname",
                "step": 1,
                "kind": "reads_only",
                "message": "Only checks that it can read this: nothing it says is checked.",
            }
        ],
    },
}

SCENARIO_HAS_RUNS = {"detail": "Scenario scn-ssh-password-auth-check has 2 runs, so it can't be deleted"}

# POST /api/scenarios/{scenario_id}/trial (3.7): the written draft above, tried on a temporary range. Its
# one step passed, since the file can be read, which is all it checks.
SCENARIO_TRIAL = {
    "scenario_id": "scn-lab-hostname-check",
    "range_id": "trial-20261201-194512-123456",
    "passed": True,
    "test_cases": [
        {
            "test_case_id": "tc-lab-hostname",
            "action": "Read the target's configuration file.",
            "expected_outcome": "It names the lab hostname.",
            "actual_outcome": (
                "Step 1 of 1, in target ocmer-trial-20261201-194512-123456-linux-target-1: "
                "cat /etc/ocmer/config/target.conf\nPassed: ended with exit code 0, as expected (0.2 s).\n"
                "Output: profile=lab\nhostname=ocmer-lab-target\npurpose=lab-emulation-target"
            ),
            "result": "pass",
            "duration_seconds": 0.21,
        }
    ],
    "error": None,
    "cleanup_status": "verified",
    "cleanup_error": None,
}

TRIAL_BUSY = {"detail": "Another draft is being tried. Try again when it's finished."}

SCENARIO_NOT_APPROVED = {
    "detail": "Scenario scn-ai-draft-0001 is waiting for approval; only approved scenarios can be run"
}

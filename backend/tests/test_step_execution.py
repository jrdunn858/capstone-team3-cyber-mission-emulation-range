"""Executing a run's test cases (2.6.3): each step run in its container and judged, each result recorded.

No Docker or database: run_step is tested against a stand-in docker program, and the executor with
the docker fixture's fake steps and a stand-in for record_test_result.
"""

import json
import sys
import time
from pathlib import Path

import pytest

from ocmer.api.schemas.scenarios import Scenario
from ocmer.api.schemas.scenarios import TestStep as Step  # not "TestStep", or pytest takes it for tests
from ocmer.config import settings
from ocmer.db.runs import InvalidRunTransition
from ocmer.db.runs import TestPlan as RunPlan  # not "TestPlan", or pytest takes it for tests
from ocmer.services import step_execution
from ocmer.services.attacker_event_log import AttackerEventLog
from ocmer.services.event_log import read_events
from ocmer.services.step_execution import (
    NO_STEPS,
    OUTCOME_MAX_CHARS,
    OUTCOME_OUTPUT_CHARS,
    OUTCOME_OUTPUT_LINES,
    StepRun,
    execute_test_cases,
)
from ocmer.services.step_execution import run_step as real_run_step  # before no_real_steps replaces it

RUN = "run-0001"
TARGET = f"ocmer-{RUN}-linux-target-1"
SECOND = f"ocmer-{RUN}-linux-target-2"
TOOL = f"ocmer-{RUN}-tool-1"
EXAMPLE = Path(__file__).resolve().parents[2] / "data" / "scenario.example.json"


def environment(*containers):
    """The environment as the lifecycle's start reports it."""
    return {
        "containers": [
            {"name": name, "status": "running", "role": "tool" if "-tool-" in name else "target"}
            for name in containers
        ]
    }


def step(command, **fields):
    return {"action_type": "CLI_COMMAND", "command": command, "expected_exit_code": 0, **fields}


def plan(*test_cases, tool_image=None):
    """A running run's test plan with these test cases, each a list of steps (or None for none)."""
    data = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    data["environment_config"] = {"tool_image": tool_image} if tool_image else {}
    data["test_cases"] = [
        {"test_case_id": f"tc-{number}", "action": "Check it.", "expected_outcome": "It passes.", "steps": steps}
        for number, steps in enumerate(test_cases, start=1)
    ]
    for case in data["test_cases"]:
        if case["steps"] is None:
            del case["steps"]
    return RunPlan(
        plan_id="plan", execution_id="execution", run_key=RUN, status="running",
        scenario=Scenario.model_validate(data), profile="baseline", replicas=1,
        tool_image=tool_image,
    )


class Recorded(dict):
    """What record_test_result was asked to save: test case ID -> (result, observed, seconds), and in
    .steps, test case ID -> its steps' saved results (2.6.4)."""

    def __init__(self):
        super().__init__()
        self.steps = {}


@pytest.fixture
def recorded(monkeypatch):
    """What record_test_result was asked to save (see Recorded)."""
    results = Recorded()

    def record(conn, run_key, test_case_id, result, *, actual_outcome=None, duration_seconds=None, steps=None):
        assert run_key == RUN
        results[test_case_id] = (result, actual_outcome, duration_seconds)
        results.steps[test_case_id] = steps

    monkeypatch.setattr(step_execution, "record_test_result", record)
    return results


@pytest.fixture
def running(docker):
    """A running target, a second one and a tool container, in the docker fixture's fake."""
    docker.containers.update({TARGET: "running", SECOND: "running", TOOL: "running"})
    return docker


# ---- How a test case turns out.


def test_a_test_case_passes_when_every_step_passes(running, recorded):
    running.steps["cat /etc/ocmer/config/target.conf"] = StepRun(exit_code=0, stdout="profile=lab\n", seconds=0.25)
    running.steps["test -d /target-data"] = StepRun(exit_code=0, seconds=0.5)

    execute_test_cases(None, plan([
        step("cat /etc/ocmer/config/target.conf", expected_output="profile=lab"),
        step("test -d /target-data"),
    ]), environment(TARGET))

    result, observed, seconds = recorded["tc-1"]
    assert (result, seconds) == ("pass", 0.75)
    assert observed == (
        f"Step 1 of 2, in target {TARGET}: cat /etc/ocmer/config/target.conf\n"
        'Passed: ended with exit code 0, as expected, and its output contains "profile=lab" (0.2 s).\n'
        "Output: profile=lab\n\n"
        f"Step 2 of 2, in target {TARGET}: test -d /target-data\n"
        "Passed: ended with exit code 0, as expected (0.5 s)."
    )


def test_the_first_step_that_fails_fails_the_test_case_and_the_rest_arent_run(running, recorded):
    running.steps["test -e /root/.ssh/id_rsa"] = StepRun(exit_code=0, seconds=0.1)

    execute_test_cases(None, plan([
        step("test -e /root/.ssh/id_rsa", expected_exit_code=1),
        step("true"),
        step("true"),
    ]), environment(TARGET))

    result, observed, _ = recorded["tc-1"]
    assert result == "fail"
    assert "Failed: ended with exit code 0, expected 1 (0.1 s)." in observed
    assert observed.endswith("Steps 2 to 3 weren't run.")
    assert running.steps_run == [(TARGET, "test -e /root/.ssh/id_rsa")]


def test_a_command_that_wasnt_found_says_what_its_exit_code_usually_means_and_where(running, recorded):
    """127 is how sh says it couldn't find the command, which is a puzzle to anyone who hasn't met it."""
    running.steps["nmap -sn linux-target"] = StepRun(exit_code=127, stderr="sh: 1: nmap: not found\n", seconds=0.1)
    running.steps["curl -s http://linux-target"] = StepRun(exit_code=127, stderr="sh: curl: not found\n", seconds=0.1)
    running.steps["sh -c 'exit 127'"] = StepRun(exit_code=127, seconds=0.1)

    execute_test_cases(None, plan(
        [step("nmap -sn linux-target")],
        [step("curl -s http://linux-target", run_in="tool")],
        [step("sh -c 'exit 127'", expected_exit_code=127)],
        tool_image="alpine:3.20",
    ), environment(TARGET, TOOL))

    assert recorded.steps["tc-1"][0]["summary"] == (
        "Failed: ended with exit code 127, expected 0 (0.1 s). "
        "Exit code 127 usually means the command wasn't found on the target."
    )
    assert recorded.steps["tc-2"][0]["summary"] == (
        "Failed: ended with exit code 127, expected 0 (0.1 s). "
        "Exit code 127 usually means the command wasn't found in the tool container."
    )
    # A step that expects 127 passes, and is told nothing more.
    assert recorded.steps["tc-3"][0]["summary"] == "Passed: ended with exit code 127, as expected (0.1 s)."


def test_a_step_whose_output_lacks_the_text_fails_and_says_which_text(running, recorded):
    running.steps["cat /etc/ocmer/config/target.conf"] = StepRun(exit_code=0, stdout="profile=baseline\n", seconds=0.2)

    execute_test_cases(None, plan([
        step("cat /etc/ocmer/config/target.conf", expected_output="profile=lab"), step("true"),
    ]), environment(TARGET))

    result, observed, _ = recorded["tc-1"]
    assert result == "fail"
    assert 'Failed: ended with exit code 0, but its output doesn\'t contain "profile=lab" (0.2 s).' in observed
    assert "Output: profile=baseline" in observed
    assert observed.endswith("Step 2 wasn't run.")


@pytest.mark.parametrize(
    ("step_run", "words"),
    [
        (StepRun(timed_out=True, seconds=10.2), "Ran out of time at its 10 s limit and was stopped."),
        (StepRun(too_much_output=True, seconds=1.5), "Printed more than 1,000,000 bytes of output, so it was stopped after 1.5 s."),
        (
            StepRun(problem="Error response from daemon: container x is not running"),
            "Couldn't run: Error response from daemon: container x is not running",
        ),
    ],
)
def test_a_step_that_cant_finish_errors_its_test_case_and_the_next_one_still_runs(running, recorded, step_run, words):
    running.steps["sleep 60"] = step_run

    execute_test_cases(None, plan([step("sleep 60", timeout_seconds=10), step("true")], [step("true")]), environment(TARGET))

    result, observed, _ = recorded["tc-1"]
    assert result == "error"
    assert words in observed
    assert observed.endswith("Step 2 wasn't run.")
    assert recorded["tc-2"][0] == "pass"


def test_a_test_case_with_no_steps_isnt_run_and_says_why(running, recorded):
    execute_test_cases(None, plan(None, [step("true")]), environment(TARGET))

    assert recorded["tc-1"] == ("not_run", NO_STEPS, None)
    assert recorded["tc-2"][0] == "pass"
    assert running.steps_run == [(TARGET, "true")]
    assert [event.test_case_id for event in read_events(RUN)] == ["tc-2"]


def test_the_observed_outcome_keeps_the_end_of_each_output_and_stays_short(running, recorded):
    running.steps["noisy"] = StepRun(exit_code=0, stdout="x" * 5000 + "THE END", stderr="warning\n", seconds=0.3)
    long_commands = [f"echo {'y' * 900} {number}" for number in range(8)]

    execute_test_cases(None, plan([step("noisy")], [step(command) for command in long_commands]), environment(TARGET))

    observed = recorded["tc-1"][1]
    assert f"Output: …{('x' * 5000 + 'THE END')[-OUTCOME_OUTPUT_CHARS:]}" in observed
    assert "Errors: warning" in observed
    long_one = recorded["tc-2"][1]
    assert len(long_one) == OUTCOME_MAX_CHARS
    assert "\n…\n" in long_one
    assert long_one.endswith(f"{long_commands[-1]}\nPassed: ended with exit code 0, as expected (0.1 s).")


def test_an_output_of_many_short_lines_keeps_only_its_last_lines(running, recorded):
    running.steps["yes | head -n 1000"] = StepRun(exit_code=0, stdout="y\n" * 999 + "last\n", seconds=0.2)

    execute_test_cases(None, plan([step("yes | head -n 1000")]), environment(TARGET))

    output = recorded["tc-1"][1].split("Output: ", 1)[1]
    assert output == "…" + "\n".join(["y"] * (OUTCOME_OUTPUT_LINES - 1) + ["last"])


def test_a_short_output_is_kept_whole(running, recorded):
    running.steps["cat /etc/hostname"] = StepRun(exit_code=0, stdout="ocmer-target\n", seconds=0.2)

    execute_test_cases(None, plan([step("cat /etc/hostname")]), environment(TARGET))

    assert recorded["tc-1"][1].endswith("Output: ocmer-target")


# ---- Where each step runs.


def test_target_steps_run_in_the_first_target_and_tool_steps_in_the_tool_container(running, recorded):
    execute_test_cases(None, plan(
        [step("ping -c 1 linux-target", run_in="tool"), step("hostname"), step("hostname", run_in="target")],
        tool_image="alpine:3.20",
    ), environment(TARGET, SECOND, TOOL))

    assert running.steps_run == [(TOOL, "ping -c 1 linux-target"), (TARGET, "hostname"), (TARGET, "hostname")]
    observed = recorded["tc-1"][1]
    assert f"Step 1 of 3, in the tool container {TOOL}: ping -c 1 linux-target" in observed
    assert f"Step 2 of 3, in target {TARGET}: hostname" in observed


def test_a_step_with_nowhere_to_run_errors(running, recorded):
    tool_less = environment(TARGET)  # a run's environment always has its tool; this one is broken

    execute_test_cases(None, plan([step("true", run_in="tool")], tool_image="alpine:3.20"), tool_less)

    assert recorded["tc-1"][:2] == ("error", "Step 1 of 1 couldn't run, because the run has no tool container: true")
    assert running.steps_run == []


# ---- Each step's own result, saved so runs can be compared step by step (2.6.4, 5.8.1).


def not_run(number, command, run_in="target"):
    """A step's saved result when an earlier step ended its test case."""
    return {
        "number": number, "command": command, "run_in": run_in, "result": "not_run", "container": None,
        "exit_code": None, "duration_seconds": None, "summary": None, "output": None, "errors": None,
    }


def test_each_step_is_saved_with_where_it_ran_how_it_ended_and_the_end_of_its_outputs(running, recorded):
    running.steps["cat /etc/ocmer/config/target.conf"] = StepRun(
        exit_code=0, stdout="profile=lab\nhostname=ocmer-lab-target\n", seconds=0.25
    )
    running.steps["ping -c 1 linux-target"] = StepRun(
        exit_code=0, stdout="1 packets received\n", stderr="warning: slow\n", seconds=1.0
    )

    execute_test_cases(None, plan(
        [
            step("cat /etc/ocmer/config/target.conf", expected_output="profile=lab"),
            step("ping -c 1 linux-target", run_in="tool"),
        ],
        tool_image="alpine:3.20",
    ), environment(TARGET, TOOL))

    assert recorded.steps["tc-1"] == [
        {
            "number": 1, "command": "cat /etc/ocmer/config/target.conf", "run_in": "target", "result": "pass",
            "container": TARGET, "exit_code": 0, "duration_seconds": 0.25,
            "summary": 'Passed: ended with exit code 0, as expected, and its output contains "profile=lab" (0.2 s).',
            "output": "profile=lab\nhostname=ocmer-lab-target", "errors": None,
        },
        {
            "number": 2, "command": "ping -c 1 linux-target", "run_in": "tool", "result": "pass",
            "container": TOOL, "exit_code": 0, "duration_seconds": 1.0,
            "summary": "Passed: ended with exit code 0, as expected (1.0 s).",
            "output": "1 packets received", "errors": "warning: slow",
        },
    ]


def test_the_steps_after_the_one_that_ended_the_test_case_are_saved_as_not_run(running, recorded):
    running.steps["test -e /root/.ssh/id_rsa"] = StepRun(exit_code=0, seconds=0.1)

    execute_test_cases(None, plan(
        [step("test -e /root/.ssh/id_rsa", expected_exit_code=1), step("true"), step("ls /tmp", run_in="tool")],
        tool_image="alpine:3.20",
    ), environment(TARGET, TOOL))

    first, *rest = recorded.steps["tc-1"]
    assert (first["result"], first["exit_code"], first["summary"]) == (
        "fail", 0, "Failed: ended with exit code 0, expected 1 (0.1 s).",
    )
    assert rest == [not_run(2, "true"), not_run(3, "ls /tmp", "tool")]


def test_a_step_that_ran_out_of_time_is_saved_as_an_error_with_no_exit_code(running, recorded):
    running.steps["sleep 60"] = StepRun(timed_out=True, seconds=10.2)

    execute_test_cases(None, plan([step("sleep 60", timeout_seconds=10), step("true")]), environment(TARGET))

    saved, after = recorded.steps["tc-1"]
    assert (saved["result"], saved["exit_code"], saved["duration_seconds"], saved["summary"]) == (
        "error", None, 10.2, "Ran out of time at its 10 s limit and was stopped."
    )
    assert after == not_run(2, "true")


def test_a_step_with_nowhere_to_run_is_saved_as_an_error_and_the_rest_as_not_run(running, recorded):
    tool_less = environment(TARGET)

    execute_test_cases(None, plan([step("ls", run_in="tool"), step("true")], tool_image="alpine:3.20"), tool_less)

    saved, after = recorded.steps["tc-1"]
    assert (saved["result"], saved["container"], saved["summary"]) == (
        "error", None, "Couldn't run, because the run has no tool container."
    )
    assert after == not_run(2, "true")


def test_a_test_case_with_no_steps_saves_an_empty_list_of_steps(running, recorded):
    execute_test_cases(None, plan(None, [step("true")]), environment(TARGET))

    assert recorded.steps["tc-1"] == []
    assert [saved["result"] for saved in recorded.steps["tc-2"]] == ["pass"]


def test_an_output_with_windows_line_endings_kept_whole_isnt_marked_as_cut(running, recorded):
    # The target's config files come from the repository, which a Windows checkout gives CRLF endings.
    running.steps["cat /etc/ocmer/config/target.conf"] = StepRun(
        exit_code=0, stdout="# Lab configuration\r\nprofile=lab\r\n", seconds=0.2
    )

    execute_test_cases(None, plan([step("cat /etc/ocmer/config/target.conf")]), environment(TARGET))

    assert recorded.steps["tc-1"][0]["output"] == "# Lab configuration\nprofile=lab"
    assert recorded["tc-1"][1].endswith("Output: # Lab configuration\nprofile=lab")


def test_a_steps_saved_output_keeps_only_its_end_as_the_observed_outcome_does(running, recorded):
    running.steps["seq 1 30"] = StepRun(exit_code=0, stdout="".join(f"{n}\n" for n in range(1, 31)), seconds=0.1)

    execute_test_cases(None, plan([step("seq 1 30")]), environment(TARGET))

    output = recorded.steps["tc-1"][0]["output"]
    assert output == "…" + "\n".join(str(n) for n in range(31 - OUTCOME_OUTPUT_LINES, 31))
    assert f"Output: {output}" in recorded["tc-1"][1]


# ---- Attacker events (Epic 4.4): what the run's page shows was done.


def test_each_step_run_is_an_attacker_event_of_its_test_case(running, recorded):
    running.steps["false"] = StepRun(exit_code=1, seconds=0.1)

    execute_test_cases(None, plan(
        [step("id"), step("ping -c 1 linux-target", run_in="tool")], [step("false"), step("never")],
        tool_image="alpine:3.20",
    ), environment(TARGET, TOOL))

    events = read_events(RUN)
    assert [(event.action, event.test_case_id, event.detail) for event in events] == [
        ("command_execution", "tc-1", f"In target {TARGET}: id"),
        ("command_execution", "tc-1", f"In the tool container {TOOL}: ping -c 1 linux-target"),
        # The step that failed is still something that was done; the one after it never ran.
        ("command_execution", "tc-2", f"In target {TARGET}: false"),
    ]
    assert [event.timestamp for event in events] == sorted(event.timestamp for event in events)


def test_an_event_log_that_cant_be_written_doesnt_stop_the_test_cases(running, recorded, monkeypatch):
    def full(self, event):
        raise OSError("No space left on device")

    monkeypatch.setattr(AttackerEventLog, "append", full)

    execute_test_cases(None, plan([step("true")], [step("true")]), environment(TARGET))

    assert [recorded[case][0] for case in ("tc-1", "tc-2")] == ["pass", "pass"]


# ---- A look at the targets after each test case (Epic 4.7.2), for the attack footprint.


def test_the_targets_are_looked_at_after_each_test_case_that_ran(running, recorded):
    order = []
    running.steps["false"] = StepRun(exit_code=1, seconds=0.1)

    def look(test_case_id):
        # Each look comes after its test case's result is saved.
        order.append(("look", test_case_id, test_case_id in recorded))

    execute_test_cases(None, plan([step("true")], None, [step("false")]), environment(TARGET), look=look)

    # A test case that wasn't run gets no look; a failed one does, as what it did is evidence too.
    assert order == [("look", "tc-1", True), ("look", "tc-3", True)]


def test_a_look_that_fails_is_logged_and_the_test_cases_carry_on(running, recorded, caplog):
    def broken_look(test_case_id):
        raise RuntimeError("Collection must run while its target environment exists")

    execute_test_cases(None, plan([step("true")], [step("true")]), environment(TARGET), look=broken_look)

    assert [recorded[case][0] for case in ("tc-1", "tc-2")] == ["pass", "pass"]
    failed = [record.getMessage() for record in caplog.records if "look_failed" in record.getMessage()]
    assert failed == [
        f"range_id={RUN} op=environment_collection event=look_failed test_case={case} "
        "error=Collection must run while its target environment exists"
        for case in ("tc-1", "tc-2")
    ]


def test_a_test_case_whose_result_is_refused_gets_no_look(running, monkeypatch):
    looks = []

    def refuse(conn, run_key, test_case_id, result, **fields):
        raise InvalidRunTransition(f"Run {run_key!r} is being killed; no more test case results can be recorded")

    monkeypatch.setattr(step_execution, "record_test_result", refuse)

    with pytest.raises(InvalidRunTransition):
        execute_test_cases(None, plan([step("true")]), environment(TARGET), look=looks.append)

    assert looks == []


# ---- A kill, or a stop at the run's time limit (5.14.3, 5.14.4).


def test_a_refused_result_is_let_through_and_nothing_more_runs(running, monkeypatch):
    def refuse(conn, run_key, test_case_id, result, **fields):
        raise InvalidRunTransition(f"Run {run_key!r} is being killed; no more test case results can be recorded")

    monkeypatch.setattr(step_execution, "record_test_result", refuse)

    with pytest.raises(InvalidRunTransition):
        execute_test_cases(None, plan([step("first")], [step("second")]), environment(TARGET))

    assert running.steps_run == [(TARGET, "first")]


# ---- run_step: one docker exec, against a stand-in for Docker's command line.

FAKE_DOCKER = """
import json, sys, time
args = sys.argv[1:]
spec = json.loads(args[-1])
if spec.get("echo_argv"):
    sys.stdout.buffer.write(json.dumps(args).encode())
# Bytes, as Docker passes on a Linux command's output: no line endings changed on Windows.
sys.stdout.buffer.write(bytes.fromhex(spec.get("stdout_hex", "")))
sys.stdout.buffer.write(spec.get("stdout", "").encode())
sys.stderr.buffer.write(spec.get("stderr", "").encode())
sys.stdout.flush()
sys.stderr.flush()
for _ in range(spec.get("flood", 0)):
    sys.stdout.buffer.write(b"y\\n" * 32768)
    sys.stdout.flush()
time.sleep(spec.get("sleep", 0))
sys.exit(spec.get("exit", 0))
"""


@pytest.fixture
def fake_docker(tmp_path, monkeypatch):
    """Docker's command line is a script that does what the step's command, a JSON spec, says."""
    script = tmp_path / "fake_docker.py"
    script.write_text(FAKE_DOCKER, encoding="utf-8")
    monkeypatch.setattr(step_execution, "DOCKER_COMMAND", [sys.executable, str(script)])


def run(spec, **fields):
    """run_step with the stand-in Docker doing what spec says."""
    return real_run_step(TARGET, _step(json.dumps(spec), **fields))


def _step(command, **fields):
    return Step.model_validate(step(command, **fields))


def test_a_step_runs_under_timeout_inside_its_container(fake_docker):
    spec = json.dumps({"echo_argv": True})

    ran = real_run_step(TARGET, _step(spec, timeout_seconds=12))

    assert json.loads(ran.stdout) == ["exec", TARGET, "timeout", "-s", "KILL", "12", "sh", "-c", spec]
    assert ran.exit_code == 0


def test_the_exit_code_and_both_outputs_come_back(fake_docker):
    ran = run({"stdout": "profile=lab\n", "stderr": "a warning\n", "exit": 3, "stdout_hex": "ff"})

    assert (ran.exit_code, ran.stderr, ran.problem, ran.timed_out) == (3, "a warning\n", None, False)
    assert ran.stdout == "�profile=lab\n"  # bytes that aren't UTF-8 are replaced, not an error
    assert ran.seconds > 0


def test_a_step_that_prints_too_much_is_stopped(fake_docker, monkeypatch):
    monkeypatch.setattr(step_execution, "OUTPUT_LIMIT_BYTES", 100_000)
    started = time.monotonic()

    ran = run({"flood": 1000, "sleep": 30})

    assert ran.too_much_output
    assert ran.exit_code is None
    assert time.monotonic() - started < 10
    assert len(ran.stdout) <= 100_000


def test_a_command_killed_at_its_time_limit_ran_out_of_time(fake_docker):
    # As timeout -s KILL ends it inside the container: exit 137, once the limit has passed.
    ran = run({"sleep": 1.1, "exit": 137}, timeout_seconds=1)

    assert ran.timed_out
    assert ran.exit_code is None


def test_a_command_that_exits_137_by_itself_didnt_run_out_of_time(fake_docker):
    ran = run({"exit": 137}, timeout_seconds=5)

    assert (ran.timed_out, ran.exit_code) == (False, 137)


def test_a_docker_exec_that_doesnt_return_is_given_up_on(fake_docker, monkeypatch):
    monkeypatch.setattr(step_execution, "BACKSTOP_SECONDS", 0.5)
    started = time.monotonic()

    ran = run({"sleep": 30}, timeout_seconds=1)

    assert ran.timed_out
    assert time.monotonic() - started < 10


@pytest.mark.parametrize(
    ("stderr", "exit_code", "problem"),
    [
        (
            "Error response from daemon: container abc is not running\n",
            1,
            "Error response from daemon: container abc is not running",
        ),
        (
            'OCI runtime exec failed: exec failed: unable to start container process: exec: "timeout": '
            "executable file not found in $PATH: unknown\n",
            127,
            "the container has no timeout command, so the step's time limit can't be kept",
        ),
        ("error during connect: this error may indicate that the docker daemon is not running\n", 1,
         "error during connect: this error may indicate that the docker daemon is not running"),
    ],
)
def test_dockers_own_failures_are_why_the_step_couldnt_run(fake_docker, stderr, exit_code, problem):
    ran = run({"stderr": stderr, "exit": exit_code})

    assert (ran.problem, ran.exit_code) == (problem, None)


def test_the_commands_own_failure_is_its_exit_code(fake_docker):
    ran = run({"stderr": "sh: nmap: not found\n", "exit": 127})

    assert (ran.problem, ran.exit_code) == (None, 127)


def test_a_command_docker_cant_be_given_is_a_problem(fake_docker):
    ran = real_run_step(TARGET, _step("echo a\x00b"))

    assert ran.problem is not None and ran.problem.startswith("docker exec couldn't be started")


def test_events_go_where_the_run_page_reads_them(running, recorded):
    execute_test_cases(None, plan([step("id")]), environment(TARGET))

    assert (Path(settings.data_dir) / "runs" / RUN / "events.jsonl").is_file()
    assert len(read_events(RUN)) == 1

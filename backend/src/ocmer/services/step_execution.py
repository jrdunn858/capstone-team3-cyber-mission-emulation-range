"""Execute a run's test cases: each step's command in its container, judged by its pass check (2.6.3).

The run pipeline (ocmer.services.run_pipeline) calls execute_test_cases once the run's environment
is up and the run is running. For each of the scenario's test cases, in order:

- A test case with no steps isn't run: it's recorded as not_run, with the reason.
- Otherwise its steps run in order, each with docker exec in the container containers_for_step
  names (2.6.2): the run's first target, or its tool container for a step whose run_in is "tool".
  As each step starts it's logged as an attacker event (command_execution, Epic 4.4), tagged with
  its test case, so the run's page shows what was done.
- A step passes by its pass check, TestStep.passes (2.6.1). The test case passes when every step
  passes. It fails at the first step that doesn't, and it errors at the first step that runs out of
  time, prints more than OUTPUT_LIMIT_BYTES, or can't run at all. Either way the steps after that
  one aren't run, and the next test case still runs.
- Its result is saved with record_test_result, with what was observed (each step's command, where
  it ran, how it ended and the end of its output, kept to OUTCOME_MAX_CHARS), how long its steps
  took, and each step's own result as data (2.6.4, StepReport), the steps after the one that ended
  it as not run. Runs of one scenario on different settings are compared step by step with those
  (5.8.1).
- Then, when the pipeline hands over a look (its environment collector's capture, Epic 4.7.2), the
  targets are looked at for that test case, so what they were seen doing right after its steps is
  tagged with its ID. The run's attack footprint (Epic 4.8) pairs a test case's commands with its own
  look, which is the evidence a complete footprint needs. A test case that wasn't run gets no look,
  and a look that fails is logged and skipped: it never changes how a test case or the run ends.

A step's time limit is kept inside its container, with timeout -s KILL, so a command that runs too
long is stopped there: a docker exec that's given up on leaves its command running in the container.
So a container needs the timeout command, which the target image and busybox-based images such as
Alpine have; in one without it, the step errors and says so. The docker exec call itself gets
BACKSTOP_SECONDS more, in case Docker stops answering. busybox's timeout stops only the command's own
shell, so in a busybox-based tool container the rest of a pipeline (a | b) can outlive it until the
run's environment is removed.

When an operator kills the run, or OCMER stops it at its time limit (5.14.4), record_test_result
raises InvalidRunTransition. It's let through: the pipeline then stops and cleans up, and the test
case in progress is recorded as not run. The kill removes the containers first, which ends a step
running in one.
"""

from __future__ import annotations

import logging
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from typing import IO, Any

import psycopg

from ocmer.api.schemas.scenarios import TestCase, TestStep
from ocmer.db.runs import TestPlan, record_test_result
from ocmer.services.attacker_event_log import AttackerEventLog
from ocmer.services.attacker_event_recorder import AttackerEventRecorder
from ocmer.services.attacker_events import AttackerAction
from ocmer.services import target_types
from ocmer.services.range_lifecycle import TARGET_ROLE, TOOL_ROLE
from ocmer.services.target_types import TargetType, TargetTypeError

# The run pipeline's logger, so the run's records stay together in lifecycle.log.
logger = logging.getLogger("ocmer.lifecycle")

DOCKER_COMMAND = ["docker"]
"""How Docker's command line is started. Tests put a stand-in here."""

OUTPUT_LIMIT_BYTES = 1_000_000
"""The most a step may print on each of its outputs (standard output and errors).

Its output is read into memory to check it, and a command such as yes would fill that within its
time limit, so a step that prints more is stopped and errors.
"""

OUTCOME_OUTPUT_CHARS = 500
OUTCOME_OUTPUT_LINES = 20
"""How much of the end of each of a step's outputs its test case's observed outcome keeps: at most
OUTCOME_OUTPUT_CHARS characters on at most OUTCOME_OUTPUT_LINES lines."""

OUTCOME_MAX_CHARS = 4000
"""The longest a test case's observed outcome can be. The run page shows it whole."""

BACKSTOP_SECONDS = 15
"""How much longer than a step's time limit its docker exec call may take before it's given up on."""

KILLED_EXIT_CODE = 137
"""How docker exec reports a command killed with SIGKILL (128 + 9), as timeout -s KILL does at the limit."""

NO_STEPS = "No steps, so it wasn't run."

COMMAND_NOT_FOUND_EXIT_CODE = 127
"""How sh reports a command it couldn't find: a misspelt name, or a program the container doesn't have."""

# How Docker's own failures start, as opposed to the step's command failing.
_DOCKER_FAILURES = (
    "error response from daemon",
    "oci runtime exec failed",
    "cannot connect to the docker daemon",
    "error during connect",
)


def containers_for_step(environment: dict[str, Any], step: TestStep) -> list[str]:
    """The containers a step can run in (2.6.2), from the running environment as the lifecycle's start reports it.

    A step whose run_in is "tool" runs in the run's tool container, so the answer is that one
    container. Any other step runs in a target, so the answer is every target, in name order; a step
    runs in the first. An empty answer means the environment has no such container, which the
    scenario check (a "tool" step needs a tool image) and provisioning (a tool image gets a tool
    container) rule out.
    """
    wanted = TOOL_ROLE if step.runs_in_tool else TARGET_ROLE
    return [entry["name"] for entry in environment.get("containers", []) if entry.get("role", TARGET_ROLE) == wanted]


@dataclass(frozen=True)
class StepRun:
    """How one run of a step's command went, as run_step reports it."""

    exit_code: int | None = None
    """The command's exit code, or None when it didn't finish: then timed_out, too_much_output or problem says why."""
    stdout: str = ""
    stderr: str = ""
    seconds: float = 0.0
    timed_out: bool = False
    too_much_output: bool = False
    problem: str | None = None
    """Why the command couldn't run at all, in Docker's words; None when it ran."""


@dataclass(frozen=True)
class StepReport:
    """How one of a test case's steps turned out, as it's saved with the test case's result (2.6.4).

    result is pass, fail or error for a step that was run, as _judge decides, and not_run for one after
    the step that ended its test case. summary is how it ended in the words the observed outcome uses,
    and output and errors the end of each of its outputs as the observed outcome keeps them, so runs of
    one scenario can be compared step by step (5.8.1).
    """

    number: int
    command: str
    run_in: str  # "target" or "tool"
    result: str
    container: str | None = None
    exit_code: int | None = None
    duration_seconds: float | None = None
    summary: str | None = None
    output: str | None = None
    errors: str | None = None

    def as_saved(self) -> dict[str, Any]:
        """The step as record_test_result saves it, and the run's API answer shows it."""
        return asdict(self)


@dataclass(frozen=True)
class CaseOutcome:
    """How a test case turned out, as record_test_result takes it."""

    result: str
    observed: str
    seconds: float | None
    steps: tuple[StepReport, ...] = ()


def execute_test_cases(
    conn: psycopg.Connection,
    test_plan: TestPlan,
    environment: dict[str, Any],
    *,
    events: AttackerEventRecorder | None = None,
    look: Callable[[str], None] | None = None,
) -> None:
    """Execute each of the plan's test cases in order, and save how each turned out (see the module's description).

    events is where the steps are logged as attacker events; by default the run's event log, which
    the run's page reads. look, when given, looks at the targets for a test case, given its ID, after
    its result is saved. InvalidRunTransition from record_test_result is let through.
    """
    run_key = test_plan.run_key
    if events is None:
        events = AttackerEventRecorder(run_key, event_log=AttackerEventLog(run_key))
    for test_case in test_plan.scenario.test_cases:
        outcome = execute_test_case(test_case, environment, events)
        record_test_result(
            conn,
            run_key,
            test_case.test_case_id,
            outcome.result,
            actual_outcome=outcome.observed,
            duration_seconds=outcome.seconds,
            steps=[step.as_saved() for step in outcome.steps],
        )
        if look is not None and outcome.result != "not_run":
            _look_safely(look, run_key, test_case.test_case_id)


def _look_safely(look: Callable[[str], None], run_key: str, test_case_id: str) -> None:
    """Look at the targets for a test case. Nothing about looking can change how a test case or the run ends."""
    try:
        look(test_case_id)
    except Exception as error:
        logger.warning(
            "range_id=%s op=environment_collection event=look_failed test_case=%s error=%s",
            run_key,
            test_case_id,
            error,
        )


def execute_test_case(
    test_case: TestCase, environment: dict[str, Any], events: AttackerEventRecorder
) -> CaseOutcome:
    """Run a test case's steps in order, up to the first that doesn't pass, and say how it turned out."""
    steps = test_case.steps or []
    if not steps:
        return CaseOutcome("not_run", NO_STEPS, None)
    # What the targets are, as the lifecycle's start reports it (1.8.1): it says how a command runs in them.
    target = target_types.TARGET_TYPES.get(environment.get("target_type", target_types.DEFAULT_TARGET_TYPE))

    blocks: list[str] = []
    reports: list[StepReport] = []
    seconds = 0.0
    result = "pass"
    ran = 0
    for number, step in enumerate(steps, start=1):
        ran = number
        heading = f"Step {number} of {len(steps)}"
        containers = containers_for_step(environment, step)
        if not containers:
            missing = "tool container" if step.runs_in_tool else "target"
            blocks.append(f"{heading} couldn't run, because the run has no {missing}: {step.command}")
            reports.append(
                StepReport(
                    number, step.command, _run_in(step), "error",
                    summary=f"Couldn't run, because the run has no {missing}.",
                )
            )
            result = "error"
            break
        container = containers[0]
        place = f"the tool container {container}" if step.runs_in_tool else f"target {container}"
        # Logged as it starts, so it's on the run's page even if the step never finishes. A log that
        # can't be written is counted and logged by the recorder, and never stops the test case.
        events.record_action_safely(
            AttackerAction.COMMAND_EXECUTION.value,
            source="attacker_execution",
            test_case_id=test_case.test_case_id,
            detail=f"In {place}: {step.command}",
        )
        step_run = run_step(container, step, target=None if step.runs_in_tool else target)
        seconds += step_run.seconds
        verdict, step_result = _judge(step, step_run)
        blocks.append(_describe(f"{heading}, in {place}: {step.command}", verdict, step_run))
        reports.append(
            StepReport(
                number, step.command, _run_in(step), step_result,
                container=container,
                exit_code=step_run.exit_code,
                duration_seconds=step_run.seconds,
                summary=verdict,
                output=_end_of(step_run.stdout),
                errors=_end_of(step_run.stderr),
            )
        )
        if step_result != "pass":
            result = step_result
            break

    if ran < len(steps):
        first = ran + 1
        blocks.append(
            f"Step {first} wasn't run." if first == len(steps) else f"Steps {first} to {len(steps)} weren't run."
        )
        reports += [
            StepReport(number, step.command, _run_in(step), "not_run")
            for number, step in enumerate(steps[ran:], start=first)
        ]
    return CaseOutcome(
        result, _bounded("\n\n".join(blocks), OUTCOME_MAX_CHARS), round(seconds, 3), tuple(reports)
    )


def _run_in(step: TestStep) -> str:
    """Where a step runs, as its saved result says it: "tool" or "target"."""
    return "tool" if step.runs_in_tool else "target"


def _end_of(text: str) -> str | None:
    """The end of one of a step's outputs as its saved result keeps it, as _describe does; None if it printed nothing."""
    kept = text.rstrip()
    return _tail(kept) if kept else None


def run_step(container: str, step: TestStep, target: TargetType | None = None) -> StepRun:
    """Run a step's command once with docker exec, under the step's time limit, and report how it went.

    target is the container's target type (1.8.1), which says how a command runs in it; None for the
    tool container, or a target whose type isn't known, where it runs with sh and timeout. A target
    type that can't run a command gives the step a problem saying so, and Docker isn't asked.
    """
    limit = step.time_limit_seconds
    try:
        command = target_types.command_argv(target, step.command, limit)
    except TargetTypeError as error:
        return StepRun(problem=str(error))
    argv = [*DOCKER_COMMAND, "exec", container, *command]
    started = time.monotonic()
    try:
        process = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except (OSError, ValueError) as error:  # ValueError: a NUL character in the command
        return StepRun(problem=f"docker exec couldn't be started: {error}")

    with process:
        stdout = _Capture(process, process.stdout)
        stderr = _Capture(process, process.stderr)
        backstop = False
        try:
            process.wait(timeout=limit + BACKSTOP_SECONDS)
        except subprocess.TimeoutExpired:
            backstop = True
            process.kill()
            process.wait()
        stdout.join(timeout=5)
        stderr.join(timeout=5)
    seconds = round(time.monotonic() - started, 3)
    out, err = stdout.text(), stderr.text()

    if stdout.over or stderr.over:
        return StepRun(stdout=out, stderr=err, seconds=seconds, too_much_output=True)
    if backstop or (process.returncode == KILLED_EXIT_CODE and seconds >= limit):
        return StepRun(stdout=out, stderr=err, seconds=seconds, timed_out=True)
    problem = _docker_problem(process.returncode, err)
    if problem is not None:
        return StepRun(stdout=out, stderr=err, seconds=seconds, problem=problem)
    return StepRun(exit_code=process.returncode, stdout=out, stderr=err, seconds=seconds)


class _Capture(threading.Thread):
    """Reads one of a process's outputs, keeping up to OUTPUT_LIMIT_BYTES and stopping the process past that."""

    def __init__(self, process: subprocess.Popen, stream: IO[bytes]) -> None:
        super().__init__(daemon=True)
        self._process = process
        self._stream = stream
        self.data = bytearray()
        self.over = False
        self.start()

    def run(self) -> None:
        try:
            while chunk := self._stream.read1(65536):  # type: ignore[attr-defined]
                if self.over:
                    continue  # read on until the process has gone, so it never blocks writing
                if len(self.data) + len(chunk) > OUTPUT_LIMIT_BYTES:
                    self.over = True
                    self._process.kill()
                    continue
                self.data += chunk
        except (OSError, ValueError):
            pass  # the stream was closed under it: what was read so far is kept

    def text(self) -> str:
        return bytes(self.data).decode("utf-8", errors="replace")


def _docker_problem(exit_code: int, stderr: str) -> str | None:
    """Why docker exec itself failed, when it did, rather than the step's command; otherwise None."""
    if exit_code == 0:
        return None
    if 'exec: "timeout"' in stderr:
        return "the container has no timeout command, so the step's time limit can't be kept"
    first = next((line.strip() for line in stderr.splitlines() if line.strip()), "")
    if first.lower().startswith(_DOCKER_FAILURES):
        return first
    return None


def _judge(step: TestStep, run: StepRun) -> tuple[str, str]:
    """How the step ended, in words, and what it makes its test case: pass, fail or error."""
    if run.problem is not None:
        return f"Couldn't run: {run.problem}", "error"
    if run.too_much_output:
        return (
            f"Printed more than {OUTPUT_LIMIT_BYTES:,} bytes of output, so it was stopped after "
            f"{_duration(run.seconds)}.",
            "error",
        )
    if run.timed_out:
        return f"Ran out of time at its {step.time_limit_seconds} s limit and was stopped.", "error"
    # The result comes first and the exit code is named as one, so the line reads without knowing Linux.
    ended = f"ended with exit code {run.exit_code}"
    took = f"({_duration(run.seconds)})"
    if step.passes(run.exit_code, run.stdout):
        if step.expected_output is None:
            return f"Passed: {ended}, as expected {took}.", "pass"
        return f'Passed: {ended}, as expected, and its output contains "{step.expected_output}" {took}.', "pass"
    if run.exit_code != step.expected_exit_code:
        verdict = f"Failed: {ended}, expected {step.expected_exit_code} {took}."
        if run.exit_code == COMMAND_NOT_FOUND_EXIT_CODE:
            place = "in the tool container" if step.runs_in_tool else "on the target"
            verdict += f" Exit code {run.exit_code} usually means the command wasn't found {place}."
        return verdict, "fail"
    return f'Failed: {ended}, but its output doesn\'t contain "{step.expected_output}" {took}.', "fail"


def _describe(heading: str, verdict: str, run: StepRun) -> str:
    """A step as its test case's observed outcome shows it: what ran where, how it ended, and the end of its output."""
    lines = [heading, verdict]
    for label, text in (("Output", run.stdout), ("Errors", run.stderr)):
        kept = text.rstrip()
        if kept:
            lines.append(f"{label}: {_tail(kept)}")
    return "\n".join(lines)


def _tail(text: str) -> str:
    """The end of an output: its last OUTCOME_OUTPUT_LINES lines and OUTCOME_OUTPUT_CHARS characters, after "…" if cut.

    Its lines are joined with "\\n" whatever ended them, so an output with Windows line endings, such as
    a file from a Windows checkout of the repository, isn't marked as cut when it was kept whole.
    """
    lines = text.splitlines()
    joined = "\n".join(lines[-OUTCOME_OUTPUT_LINES:])
    kept = joined[-OUTCOME_OUTPUT_CHARS:]
    cut = len(lines) > OUTCOME_OUTPUT_LINES or len(joined) > OUTCOME_OUTPUT_CHARS
    return f"…{kept}" if cut else kept


def _duration(seconds: float) -> str:
    return f"{seconds:.1f} s" if seconds >= 0.1 else "under 0.1 s"


def _bounded(text: str, limit: int) -> str:
    """The text, or its start and end around a gap when it's longer than limit."""
    if len(text) <= limit:
        return text
    gap = "\n…\n"
    start = (limit - len(gap)) // 3
    end = limit - len(gap) - start
    return f"{text[:start]}{gap}{text[-end:]}"

"""Epic 4.7.2: observe real run-scoped Docker targets while they exist.

The run pipeline starts this collector after provisioning and stops it before
teardown. It does not independently poll for short-lived run environments.
Observations are probes and Docker states, never scenario-requested settings.
A command-response probe shows container responsiveness, NOT SSH/HTTP success.
For actual service responses, the Testing Center may call probe_tcp() during
an execution step once 2.6.3 implements that step.
"""

from __future__ import annotations

import logging
import re
import subprocess
import time
from datetime import datetime, timezone
from typing import Callable, Protocol, Sequence

from ocmer.services.environment_event_log import EnvironmentEventLog
from ocmer.services.environment_events import (
    RecoveryCheckEvent,
    ResourceObservationEvent,
    ResponseOutcome,
    TargetIdentityEvent,
    TargetResponseEvent,
)
from ocmer.services.event_log import event_log_path
from ocmer.services.run_keys import is_valid_run_key

logger = logging.getLogger("ocmer.environment")

# Each probe is bounded, including Docker daemon hangs. A failing probe only
# loses that observation, not the run's evaluation or other records.
PROBE_TIMEOUT_SECONDS = 3


class LifecycleStatus(Protocol):
    def status(self, range_id: str) -> dict: ...


class RunEnvironmentCollector:
    """Collect baseline and follow-up observations for one active run.

    start(): inspect/probe the running environment immediately.
    capture(test_case_id=...): optionally capture during a Testing Center step.
    stop(): inspect/probe a final time before destructive teardown.

    Only containers named ocmer-<run_id>-linux-target-<n> from the *same*
    lifecycle status report are considered. Unseen or unrelated resources are
    never counted as affected, and recovery requires a failed probe followed
    by an observed successful probe.
    """

    def __init__(
        self,
        run_id: str,
        lifecycle: LifecycleStatus,
        *,
        log: EnvironmentEventLog | None = None,
        runner: Callable | None = None,
        clock: Callable[[], datetime] | None = None,
        timer: Callable[[], float] | None = None,
    ) -> None:
        # Validate before constructing paths or invoking Docker.
        if not is_valid_run_key(run_id) or len(run_id) <= len("run-"):
            raise ValueError("A valid run ID is required")
        event_log_path(run_id)
        self.run_id = run_id
        self.lifecycle = lifecycle
        self.log = log if log is not None else EnvironmentEventLog(run_id)
        if self.log.run_id != run_id:
            raise ValueError("Collector and environment log must belong to the same run")
        self.runner = runner if runner is not None else subprocess.run
        self.clock = clock if clock is not None else lambda: datetime.now(timezone.utc)
        self.timer = timer if timer is not None else time.monotonic
        self._names = re.compile(rf"ocmer-{re.escape(run_id)}-linux-target-[1-9][0-9]*\Z")
        self._baselines: dict[str, tuple[str, datetime]] = {}
        self._failed_probes: dict[str, datetime] = {}
        self._identity_attempted: set[str] = set()
        self.active = False
        self.events_recorded = 0
        self.logging_failures = 0

    def _save(self, event) -> None:
        try:
            self.log.append(event)
            self.events_recorded += 1
        except (OSError, ValueError, TypeError) as error:
            self.logging_failures += 1
            logger.warning("run=%s environment_event_not_saved: %s", self.run_id, error)

    def start(self) -> None:
        if self.active:
            raise RuntimeError("Environment collection already started")
        self.active = True
        self.capture()

    def stop(self) -> None:
        if self.active:
            try:
                self.capture()
            finally:
                self.active = False

    def _containers(self) -> list[tuple[str, str]]:
        try:
            report = self.lifecycle.status(self.run_id)
        except Exception as error:
            logger.warning("run=%s target_status_unavailable: %s", self.run_id, error)
            return []
        if not isinstance(report, dict) or report.get("range_id") != self.run_id:
            logger.warning("run=%s target_status_mismatched", self.run_id)
            return []
        containers = report.get("containers", [])
        if not isinstance(containers, list):
            return []
        found = []
        for entry in containers:
            if not isinstance(entry, dict):
                continue
            name, status = entry.get("name"), entry.get("status")
            if isinstance(name, str) and self._names.fullmatch(name) and isinstance(status, str):
                found.append((name, status))
        return sorted(set(found))

    def _call(self, args: list[str]):
        began = self.timer()
        try:
            process = self.runner(
                args,
                capture_output=True,
                text=True,
                check=False,
                timeout=PROBE_TIMEOUT_SECONDS,
            )
            elapsed_ms = max(0.0, (self.timer() - began) * 1000)
            return process, elapsed_ms, None
        except subprocess.TimeoutExpired:
            return None, None, ResponseOutcome.TIMED_OUT
        except (OSError, subprocess.SubprocessError):
            return None, None, ResponseOutcome.UNREACHABLE

    def _identity(self, name: str, test_case_id: str | None) -> None:
        if name in self._identity_attempted:
            return
        self._identity_attempted.add(name)
        result, _, failure = self._call(["docker", "exec", name, "cat", "/etc/os-release"])
        if failure is not None or result is None or result.returncode != 0:
            return
        fields: dict[str, str] = {}
        for line in result.stdout.splitlines():
            if "=" in line:
                key, value = line.split("=", 1)
                if key in ("ID", "VERSION_ID"):
                    fields[key] = value.strip().strip('"').strip("'")
        if not fields.get("ID"):
            return
        self._save(TargetIdentityEvent(
            run_id=self.run_id, timestamp=self.clock(), test_case_id=test_case_id,
            target_id=name, observed_os_id=fields["ID"],
            observed_os_version_id=fields.get("VERSION_ID") or None,
        ))

    def _response(self, name: str, args: list[str], probe: str, test_case_id: str | None) -> None:
        result, elapsed_ms, failure = self._call(args)
        if failure is not None:
            outcome = failure
        elif result is not None and result.returncode == 0:
            outcome = ResponseOutcome.RESPONDED
        elif result is not None and "connection refused" in (result.stderr or "").lower():
            outcome = ResponseOutcome.CONNECTION_REFUSED
        elif result is not None and result.returncode == 124:
            outcome = ResponseOutcome.TIMED_OUT
        else:
            outcome = ResponseOutcome.UNREACHABLE

        observed_at = self.clock()
        event = TargetResponseEvent(
            run_id=self.run_id, timestamp=observed_at, test_case_id=test_case_id,
            target_id=name, probe=probe, outcome=outcome,
            response_time_ms=elapsed_ms if outcome == ResponseOutcome.RESPONDED else None,
        )
        self._save(event)
        # A failure is evidence only for *this exact probe* on *this target*.
        key = f"{name}|{probe}"
        if outcome != ResponseOutcome.RESPONDED:
            self._failed_probes.setdefault(key, observed_at)
        elif key in self._failed_probes:
            failed_at = self._failed_probes.pop(key)
            self._save(RecoveryCheckEvent(
                run_id=self.run_id, timestamp=observed_at,
                test_case_id=test_case_id, target_id=name, source="target_probe",
                resource_id=probe, recovered=True,
                failure_observed_at=failed_at, recovered_at=observed_at,
            ))

    def capture(self, *, test_case_id: str | None = None, tcp_ports: Sequence[int] = ()) -> None:
        if not self.active:
            raise RuntimeError("Collection must run while its target environment exists")
        if any(isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535 for port in tcp_ports):
            raise ValueError("TCP probe ports must be integers between 1 and 65535")
        for name, state in self._containers():
            timestamp = self.clock()
            baseline = self._baselines.get(name)
            if baseline is None:
                self._baselines[name] = (state, timestamp)
            self._save(ResourceObservationEvent(
                run_id=self.run_id, timestamp=timestamp, test_case_id=test_case_id,
                target_id=name, source="docker_inspect", resource_kind="container",
                resource_id=name, observed_state=state,
                baseline_state=baseline[0] if baseline else None,
                baseline_observed_at=baseline[1] if baseline else None,
            ))
            if state != "running":
                continue
            self._identity(name, test_case_id)
            self._response(
                name, ["docker", "exec", name, "/bin/true"],
                f"docker-exec://{name}/bin/true", test_case_id,
            )
            for port in tcp_ports:
                self._response(
                    name,
                    ["docker", "exec", name, "bash", "-c", f"echo > /dev/tcp/127.0.0.1/{port}"],
                    f"tcp://127.0.0.1:{port}", test_case_id,
                )

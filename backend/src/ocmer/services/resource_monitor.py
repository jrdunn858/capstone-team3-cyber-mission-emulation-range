
"""Collect CPU and memory usage for a test run."""

import json
import logging
import math
import re
import subprocess
from datetime import datetime, timezone
from threading import Event, Thread

from ocmer.services.range_lifecycle import DockerComposeRangeLifecycle


logger = logging.getLogger("ocmer.evaluation")

_BYTES_PER_UNIT = {
    "B": 1,
    "kB": 1000,
    "MB": 1000**2,
    "GB": 1000**3,
    "KiB": 1024,
    "MiB": 1024**2,
    "GiB": 1024**3,
}


def _cpu_percent(value):
    """Convert Docker CPU usage to a number."""
    try:
        percent = float(value.strip().removesuffix("%"))
        if math.isfinite(percent) and percent >= 0:
            return percent
    except (AttributeError, TypeError, ValueError):
        pass

    return None


def _memory_mb(value):
    """Convert Docker memory usage to decimal MB."""
    if not isinstance(value, str):
        return None

    used = value.split("/", 1)[0].strip()
    match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*([A-Za-z]+)", used)

    if not match or match.group(2) not in _BYTES_PER_UNIT:
        return None

    return (
        float(match.group(1))
        * _BYTES_PER_UNIT[match.group(2)]
        / 1_000_000
    )


def collect_resource_sample(
    run_id,
    range_id,
    lifecycle,
    runner=None,
):
    """
    Collect CPU and memory usage for a running environment.
    Returns None when measurements are unavailable.

    Every container that is running is measured, even when another one
    isn't (for example, one target crashed), so one stopped container
    doesn't hide the others' use. runner defaults to subprocess.run,
    looked up when the sample is taken.
    """

    if runner is None:
        runner = subprocess.run

    try:
        range_status = lifecycle.status(range_id)

        names = [
            container["name"]
            for container in range_status["containers"]
            if container["status"] == "running"
        ]

        if not names:
            return None

        process = runner(
            [
                "docker",
                "stats",
                "--no-stream",
                "--format",
                "{{json .}}",
                *names,
            ],
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
        )

        rows = [
            json.loads(line)
            for line in process.stdout.splitlines()
            if line.strip()
        ]

        by_name = {row.get("Name"): row for row in rows}

        if len(rows) != len(names) or set(by_name) != set(names):
            raise ValueError("Missing container metrics")

        cpu_values = [
            _cpu_percent(by_name[name].get("CPUPerc"))
            for name in names
        ]

        memory_values = [
            _memory_mb(by_name[name].get("MemUsage"))
            for name in names
        ]

        cpu = (
            sum(cpu_values)
            if all(value is not None for value in cpu_values)
            else None
        )

        memory = (
            sum(memory_values)
            if all(value is not None for value in memory_values)
            else None
        )

        if cpu is None and memory is None:
            return None

        return {
            "run_id": run_id,
            "range_id": range_id,
            "recorded_at": datetime.now(timezone.utc).isoformat(),
            "cpu_percent": cpu,
            "memory_mb": memory,
        }

    except Exception as error:
        # Monitoring failures must not stop test execution.
        logger.warning(
            "Resource sampling failed for run %s: %s",
            run_id,
            error,
        )
        return None


class RunResourceMonitor:
    """Monitor Docker resource usage during test execution.

    on_sample, if given, is called with each sample that was taken, for
    example to save it as it comes in. If it fails, the failure is logged
    and measuring carries on.
    """

    def __init__(
        self,
        run_id,
        range_id,
        lifecycle=None,
        interval_seconds=1.0,
        runner=None,
        on_sample=None,
    ):
        if interval_seconds <= 0:
            raise ValueError("Sampling interval must be positive.")

        self.run_id = run_id
        self.range_id = range_id
        self.lifecycle = (
            lifecycle
            if lifecycle is not None
            else DockerComposeRangeLifecycle()
        )

        self.interval_seconds = interval_seconds
        self.runner = runner
        self.on_sample = on_sample
        self.samples = []

        self._stop_event = Event()
        self._thread = None

    def sample_once(self):
        """Collect and store one resource measurement."""

        sample = collect_resource_sample(
            self.run_id,
            self.range_id,
            self.lifecycle,
            self.runner,
        )

        if sample is not None:
            self.samples.append(sample)

            if self.on_sample is not None:
                try:
                    self.on_sample(sample)
                except Exception as error:
                    # Whatever is done with a sample must not stop the measuring.
                    logger.warning(
                        "Handling a resource sample failed for run %s: %s",
                        self.run_id,
                        error,
                    )

        return sample

    def _poll(self):
        """Collect measurements until stopped.

        The first one is taken as soon as monitoring starts, even if it is
        stopped right away, so a short run still gets a measurement.
        """

        while True:
            self.sample_once()

            if self._stop_event.wait(self.interval_seconds):
                break

    def start(self):
        """Start resource monitoring in the background."""

        if self._thread is not None:
            raise RuntimeError("Monitor was already started.")

        self._thread = Thread(
            target=self._poll,
            daemon=True,
        )
        self._thread.start()

    def stop(self, timeout=None):
        """Stop collecting resource measurements.

        Waits for a sample in progress to finish, for up to timeout seconds
        (with no limit by default, but a sample can take half a minute when
        Docker is slow). Returns True once monitoring has stopped, or False
        if the time limit ran out first; the sample in progress may then
        still be added to samples afterwards.
        """

        self._stop_event.set()

        if self._thread is not None:
            self._thread.join(timeout)
            return not self._thread.is_alive()

        return True

    def summary(self):
        """Return peak CPU and memory usage for the run."""

        cpu_values = [
            sample["cpu_percent"]
            for sample in self.samples
            if sample["cpu_percent"] is not None
        ]

        memory_values = [
            sample["memory_mb"]
            for sample in self.samples
            if sample["memory_mb"] is not None
        ]

        return {
            "run_id": self.run_id,
            "peak_cpu_percent": (
                max(cpu_values) if cpu_values else None
            ),
            "peak_memory_mb": (
                max(memory_values) if memory_values else None
            ),
        }

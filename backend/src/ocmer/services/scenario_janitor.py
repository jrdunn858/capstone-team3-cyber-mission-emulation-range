"""The Scenario Janitor: restore an environment to its baseline in place (story 1.6).

Task 1.6.3 implements **baseline verification** — checking whether a target
currently matches the defined baseline — and nothing else yet. Verification is
read-only: it inspects files, processes and artifacts inside the running
containers through ``docker exec`` and reports the differences; it never
modifies anything. The in-place cleanup, the restore phases and the janitor
pipeline (tasks 1.6.4+) are not implemented yet; until then, the 1.3 reset
(``reset_range.py``) is what cleans a dirty environment.

What "clean" means is defined in ``Documentation/1.6-Scenario-Janitor.md``
(*What a clean target is*): a target is clean when it is indistinguishable
from a freshly created target of the same profile, in everything a scenario
can touch. The checks, derived from the profile's baseline manifest
(``config/<profile>/baseline/manifest.json``, task 1.6.2's definition
serialized):

- **files** — byte-identical to the baseline copy (sha256), with the declared
  owner and mode when given;
- **processes** — every ``expect: running`` entry is running, every
  ``expect: absent`` entry is not, and — the default from the definition —
  any process other than PID 1 and the declared ones is residue;
- **artifacts** — nothing matching the manifest's patterns remains.

Process checks read ``/proc/<pid>/cmdline`` directly: the target image
(ubuntu:24.04 + ``sleep infinity``) doesn't ship procps, so there is no
``pgrep``/``ps`` to call. The snapshot runs as one shell pass whose glob is
expanded before any child spawns, excluding PID 1 and the snapshot's own
shell, so the check never sees itself.
"""

from __future__ import annotations

import hashlib
import json
import re
import shlex
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, field_validator

from ocmer.config import settings
from ocmer.services.range_lifecycle import (
    DOCKER_TIMEOUT_SECONDS,
    PROFILE_CONFIG_DIRS,
    RangeNotFoundError,
    RangeOperationError,
)

MANIFEST_NAME = "manifest.json"
"""The manifest file inside a profile's ``baseline/`` directory."""


class BaselineError(Exception):
    """The baseline manifest is invalid, or the baseline files it names are missing."""


# ---- The manifest (task 1.6.2's definition, serialized)


class BaselineFile(BaseModel):
    """A managed file: restored from the baseline copy, then verified."""

    source: str  # relative to the profile's baseline/ directory
    target: str  # absolute path inside the target
    owner: str | None = None  # "user:group", verified when declared
    mode: str | None = None  # octal like "0644", verified when declared

    @field_validator("target")
    @classmethod
    def _absolute_target(cls, value: str) -> str:
        if not value.startswith("/"):
            raise ValueError(f"target must be an absolute container path, got {value!r}")
        return value

    @field_validator("owner")
    @classmethod
    def _owner(cls, value: str | None) -> str | None:
        if value is not None and not re.fullmatch(r"[^:\s]+:[^:\s]+", value):
            raise ValueError(f"owner must be 'user:group', got {value!r}")
        return value

    @field_validator("mode")
    @classmethod
    def _mode(cls, value: str | None) -> str | None:
        if value is not None and not re.fullmatch(r"[0-7]{3,4}", value):
            raise ValueError(f"mode must be octal like 0644, got {value!r}")
        return value


class BaselineProcess(BaseModel):
    """A process the baseline knows about."""

    name: str
    command: str  # matched as a substring of the full command line
    expect: Literal["running", "absent"] = "running"


class BaselineManifest(BaseModel):
    """A profile's baseline: managed files, expected processes, artifact patterns."""

    files: list[BaselineFile] = []
    processes: list[BaselineProcess] = []
    artifacts: list[str] = []

    @field_validator("artifacts")
    @classmethod
    def _absolute_patterns(cls, value: list[str]) -> list[str]:
        for pattern in value:
            if not pattern.startswith("/"):
                raise ValueError(f"artifact patterns must be absolute, got {pattern!r}")
        return value


@dataclass(frozen=True)
class ManagedFile:
    """A manifest file with its baseline copy resolved and hashed on the host."""

    source: Path  # absolute host path of the baseline copy
    target: str
    owner: str | None
    mode: str | None
    sha256: str


@dataclass(frozen=True)
class Baseline:
    """A loaded baseline: what verification (and later, restoration) works against."""

    profile: str
    manifest_path: Path
    files: list[ManagedFile]
    processes: list[BaselineProcess]
    artifacts: list[str]


def load_baseline(profile: str, manifest_path: str | Path | None = None) -> Baseline:
    """Load and validate a profile's baseline manifest.

    By default the manifest is the profile's ``config/<profile>/baseline/manifest.json``
    under the repository root (the same config tree the lifecycle mounts into targets);
    ``manifest_path`` overrides where it is read from, for tests and for developing
    baselines. Raises ``BaselineError`` when the profile is unknown, the manifest is
    missing or doesn't validate, or a file's baseline copy is missing or escapes the
    baseline directory.
    """
    if manifest_path is None:
        if profile not in PROFILE_CONFIG_DIRS:
            known = ", ".join(sorted(PROFILE_CONFIG_DIRS))
            raise BaselineError(f"unknown profile {profile!r} (known profiles: {known})")
        path = Path(settings.compose_file).parent / "config" / PROFILE_CONFIG_DIRS[profile] / "baseline" / MANIFEST_NAME
    else:
        path = Path(manifest_path)
    if not path.is_file():
        raise BaselineError(f"baseline manifest not found: {path}")

    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise BaselineError(f"cannot read baseline manifest {path}: {exc}") from exc
    try:
        manifest = BaselineManifest.model_validate(raw)
    except Exception as exc:  # pydantic's ValidationError; reworded to one line
        raise BaselineError(f"invalid baseline manifest {path}: {exc}") from exc

    baseline_dir = path.parent.resolve()
    files = []
    for entry in manifest.files:
        source = (path.parent / entry.source).resolve()
        if not source.is_relative_to(baseline_dir):
            raise BaselineError(f"source {entry.source!r} escapes the baseline directory")
        if not source.is_file():
            raise BaselineError(f"baseline copy for {entry.target!r} not found: {source}")
        files.append(
            ManagedFile(
                source=source,
                target=entry.target,
                owner=entry.owner,
                mode=entry.mode,
                sha256=_sha256_file(source),
            )
        )
    return Baseline(
        profile=profile,
        manifest_path=path,
        files=files,
        processes=manifest.processes,
        artifacts=manifest.artifacts,
    )


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


# ---- Inspecting a container (read-only; every check runs through docker exec)


def _docker_exec(container: str, script: str) -> tuple[int, str]:
    """Run a shell script inside a container and answer (exit code, stdout).

    A command that fails inside the container is an answer, not an error — the
    checks read the exit code. Only Docker itself failing raises: exit code 125
    (container not running, daemon unreachable) and timeouts, as
    ``RangeOperationError`` like every other Docker call in the lifecycle.
    """
    try:
        result = subprocess.run(
            ["docker", "exec", container, "sh", "-c", script],
            capture_output=True,
            text=True,
            timeout=DOCKER_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired as exc:
        raise RangeOperationError(
            f"docker exec in {container} timed out after {DOCKER_TIMEOUT_SECONDS} seconds"
        ) from exc
    except OSError as exc:
        raise RangeOperationError(f"docker exec in {container} failed to start: {exc}") from exc
    if result.returncode == 125:  # Docker's own failure code
        detail = (result.stderr or "unknown Docker error").splitlines()[0]
        raise RangeOperationError(f"cannot check container {container}: {detail}")
    return result.returncode, result.stdout


def _process_snapshot(container: str) -> dict[int, str]:
    """Map PID -> command line for every process except PID 1 and this snapshot's own shell.

    The glob in ``/proc/[0-9]*/cmdline`` expands before the loop body runs, so the
    children each iteration spawns (``tr``) are never enumerated; PID 1 is the
    container itself (``sleep infinity``) and ``$$`` is the snapshot shell.
    """
    script = (
        "for f in /proc/[0-9]*/cmdline; do "
        "pid=${f#/proc/}; pid=${pid%/cmdline}; "
        'if [ "$pid" != 1 ] && [ "$pid" != "$$" ]; then '
        'printf "%s " "$pid"; '
        "tr '\\000' ' ' < \"$f\" 2>/dev/null; echo; fi; done"
    )
    _, output = _docker_exec(container, script)
    snapshot: dict[int, str] = {}
    for line in output.splitlines():
        pid, _, command = line.partition(" ")
        # PID 1 is the container itself; the script skips it, the parser double-checks.
        if pid.isdigit() and pid != "1" and command.strip():
            snapshot[int(pid)] = command.strip()
    return snapshot


def _file_digest(container: str, target: str) -> str | None:
    """sha256 of a file inside a container, or None when it is missing."""
    code, output = _docker_exec(container, f"sha256sum {shlex.quote(target)}")
    fields = output.split()
    if code != 0 or not fields:
        return None
    return fields[0]


def _file_owner_mode(container: str, target: str) -> tuple[str, str] | None:
    """A file's 'owner:group' and octal mode inside a container, or None when missing."""
    code, output = _docker_exec(container, f"stat -c '%U:%G %a' {shlex.quote(target)}")
    fields = output.split()
    if code != 0 or len(fields) != 2:
        return None
    return fields[0], fields[1]


def _glob(container: str, pattern: str) -> list[str]:
    """Paths inside a container matching a pattern; no match is an empty list.

    The pattern comes from the baseline manifest (trusted configuration, like
    the rest of the config tree) and is expanded by the container's shell.
    """
    code, output = _docker_exec(container, f"ls -d {pattern}")
    if code != 0:
        return []
    return [line.strip() for line in output.splitlines() if line.strip()]


# ---- Verification (task 1.6.3)


def _check(check: str, status: str, detail: str | None = None, **fields: object) -> dict:
    return {"check": check, "status": status, "detail": detail, **fields}


def _check_container(baseline: Baseline, container: str) -> dict:
    """Run every baseline check inside one container, read-only, and report them."""
    checks: list[dict] = []

    for file in baseline.files:
        digest = _file_digest(container, file.target)
        if digest is None:
            checks.append(_check("file", "fail", "missing from the target", target=file.target))
        elif digest != file.sha256:
            checks.append(_check("file", "fail", "content differs from the baseline copy", target=file.target))
        else:
            checks.append(_check("file", "pass", target=file.target))

        if file.owner is not None or file.mode is not None:
            found = _file_owner_mode(container, file.target)
            if found is None:
                checks.append(_check("file_metadata", "fail", "missing from the target", target=file.target))
            else:
                owner, mode = found
                problems = []
                if file.owner is not None and owner != file.owner:
                    problems.append(f"owner {owner}, expected {file.owner}")
                if file.mode is not None and int(mode, 8) != int(file.mode, 8):
                    problems.append(f"mode {mode}, expected {file.mode}")
                if problems:
                    checks.append(_check("file_metadata", "fail", "; ".join(problems), target=file.target))
                else:
                    checks.append(_check("file_metadata", "pass", target=file.target))

    snapshot = _process_snapshot(container)
    for process in baseline.processes:
        found = [pid for pid, command in snapshot.items() if process.command in command]
        if process.expect == "running" and not found:
            checks.append(
                _check("process", "fail", f"{process.command!r} is not running",
                       name=process.name, expect=process.expect)
            )
        elif process.expect == "absent" and found:
            checks.append(
                _check("process", "fail", f"pid {found[0]} is running {snapshot[found[0]]!r}",
                       name=process.name, expect=process.expect)
            )
        else:
            checks.append(_check("process", "pass", name=process.name, expect=process.expect))

    # The definition's default: any process that is neither PID 1 nor a declared
    # one is scenario residue. Declared expect:absent processes are known
    # leftovers — named by their own check above, not doubled up here.
    declared = [process.command for process in baseline.processes]
    strays = {pid: command for pid, command in snapshot.items() if not any(d in command for d in declared)}
    if strays:
        for pid, command in sorted(strays.items()):
            checks.append(_check("stray_process", "fail", None, pid=pid, command=command))
    else:
        checks.append(_check("stray_processes", "pass", "no processes beyond the baseline"))

    for pattern in baseline.artifacts:
        found = _glob(container, pattern)
        if found:
            checks.append(_check("artifact", "fail", ", ".join(found), pattern=pattern))
        else:
            checks.append(_check("artifact", "pass", pattern=pattern))

    failed = sum(1 for check in checks if check["status"] == "fail")
    return {
        "container": container,
        "status": "dirty" if failed else "clean",
        "checks": checks,
        "passed": len(checks) - failed,
        "failed": failed,
    }


def verify_baseline(
    range_id: str,
    lifecycle=None,
    profile: str | None = None,
    manifest_path: str | Path | None = None,
) -> dict:
    """Check whether an environment's targets currently match the baseline (task 1.6.3).

    Read-only: reports the differences, never fixes them. Every check comes from
    the range's profile baseline manifest (or ``manifest_path``, which overrides
    where it is read from — for tests and baseline development). Raises
    ``RangeNotFoundError`` for an unknown range, ``RangeOperationError`` when a
    container isn't running or Docker can't be asked, and ``BaselineError`` when
    the manifest itself is the problem. ``lifecycle`` is for tests; by default
    it's the Docker Compose lifecycle.
    """
    if lifecycle is None:
        from ocmer.services.range_lifecycle import DockerComposeRangeLifecycle

        lifecycle = DockerComposeRangeLifecycle()

    report = lifecycle.status(range_id)
    if not report["containers"]:
        raise RangeNotFoundError(f"range {range_id!r} has no containers to verify")
    not_running = [c["name"] for c in report["containers"] if c["status"] != "running"]
    if not_running:
        raise RangeOperationError(
            f"cannot verify containers that are not running: {', '.join(not_running)}; "
            "start the range first"
        )

    resolved_profile = profile or report["profile"]
    if manifest_path is None and resolved_profile == "unknown":
        raise BaselineError(
            f"range {range_id!r} has no recorded profile; pass profile= or manifest_path="
        )
    baseline = load_baseline(resolved_profile, manifest_path)

    container_reports = [
        _check_container(baseline, entry["name"]) for entry in report["containers"]
    ]
    passed = sum(entry["passed"] for entry in container_reports)
    failed = sum(entry["failed"] for entry in container_reports)
    return {
        "range_id": range_id,
        "profile": baseline.profile,
        "status": "clean" if not failed else "dirty",
        "containers": container_reports,
        "checks": {"passed": passed, "failed": failed},
        "message": (
            "Environment matches the baseline."
            if not failed
            else f"{failed} check(s) failed; see containers[].checks."
        ),
    }

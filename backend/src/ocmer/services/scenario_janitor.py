"""The Scenario Janitor: restore an environment to its baseline in place (story 1.6).

Task 1.6.3 implements **baseline verification** — checking whether a target
currently matches the defined baseline. Verification is read-only: it inspects
files, processes and artifacts inside the running containers through
``docker exec``, and each container's file changes through ``docker diff``,
and reports the differences; it never modifies anything. Tasks 1.6.4–1.6.6
implement the **in-place cleanup** — ``cleanup_range`` — which removes or
reverts scenario-generated state without destroying the target environment:
per container it kills every process the baseline doesn't declare as running,
deletes whatever matches the manifest's artifact patterns, restores
modified or missing managed files and profile config copies from the host's
baseline and config directories, and starts the processes the baseline
declares as running when they're missing, confirming every action by looking
again. Verification is the cleanup's final phase (task 1.6.7): the report
says whether the environment now matches the baseline, not just whether the
actions ran. Every check, action and outcome goes on the janitor's log trail
(task 1.6.8), the same ``data/lifecycle.log`` the lifecycle writes. Not
implemented yet: the janitor seam/endpoint (the proposed ``restore_baseline``
pipeline operation and its HTTP route); and changes outside the manifest's
surface (the contract scenarios are written to) still need the 1.3 reset
(``reset_range.py``).

What "clean" means is defined in ``Documentation/1.6-Scenario-Janitor.md``
(*What a clean target is*): a target is clean when it is indistinguishable
from a freshly created target of the same profile, in everything a scenario
can touch. The checks, derived from the profile's baseline manifest
(``config/<profile>/baseline/manifest.json``, task 1.6.2's definition
serialized) and from the profile's config:

- **files** — byte-identical to the baseline copy (sha256), with the declared
  owner and mode when given;
- **profile config** — every file the lifecycle copied into ``/etc/ocmer/config``
  when it created the environment is byte-identical to the host's
  ``config/<profile>/``. The copies are writable, so they're checked, not trusted;
- **processes** — every ``expect: running`` entry is running, every
  ``expect: absent`` entry is not, and — the default from the definition —
  any process other than PID 1 and the declared ones is residue;
- **artifacts** — nothing matching the manifest's patterns remains;
- **filesystem** — nothing else was added, changed or deleted since the image
  (``docker diff``), apart from the copied profile config.

A check that can't be made is an error, never a pass. Every script run inside
a target exits 0 once it has looked, whatever it found, so any other exit (the
container stopped, was paused or removed, or Docker can't be asked) raises
``RangeOperationError``.

Process checks read ``/proc/<pid>/cmdline`` directly: the target image
(ubuntu:24.04 + ``sleep infinity``) doesn't ship procps, so there is no
``pgrep``/``ps`` to call. The snapshot runs as one shell pass whose glob is
expanded before any child spawns, and it reports its own PID first, so PID 1
and the snapshot itself are left out and its children are never seen.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import shlex
import subprocess
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Literal

from pydantic import BaseModel, field_validator

from ocmer.config import settings
from ocmer.services.range_lifecycle import (
    DOCKER_TIMEOUT_SECONDS,
    PROFILE_CONFIG_DIRS,
    RangeError,
    RangeNotFoundError,
    RangeOperationError,
    setup_ocmer_logging,
)

logger = logging.getLogger("ocmer.janitor")
"""The janitor's logger; every record carries ``range_id=`` and ``op=`` (task 1.6.8)."""


def setup_janitor_logging(
    level: int = logging.INFO,
    log_file: str | Path | None = None,
) -> Path | None:
    """Configure janitor logging (task 1.6.8).

    Same trail file as the lifecycle — ``<OCMER_DATA_DIR>/lifecycle.log`` —
    so every range operation, lifecycle or janitor, reads as one history.
    Console output goes to stderr, keeping script JSON on stdout pipeable.
    Like the lifecycle, the service only emits records; the application
    calls this once at startup. Returns the log file path, or ``None``
    when the file could not be opened (console logging still works).
    """
    return setup_ocmer_logging(logger, level, log_file)


def _log(level: int, range_id: str, op: str, event: str, **fields: object) -> None:
    """Emit a trail entry that always carries the environment identifier, like the lifecycle's."""
    parts = [f"range_id={range_id}", f"op={op}", f"event={event}"]
    parts += [f"{key}={value}" for key, value in fields.items() if value is not None]
    logger.log(level, " ".join(parts))

MANIFEST_NAME = "manifest.json"
"""The manifest file inside a profile's ``baseline/`` directory."""

CONFIG_TARGET = "/etc/ocmer/config"
"""Where the lifecycle copies the profile's config directory in every target
(``DockerComposeRangeLifecycle._copy_profile_config``)."""

SHOWN_CHANGES = 10
"""How many unexpected file changes the filesystem check names in its detail; ``changes`` lists all."""

_CHANGE_KINDS = {"A": "added", "C": "changed", "D": "deleted"}
"""``docker diff``'s letters, as the report words them."""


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
    """A file inside the targets, checked against a copy on the host that's hashed there."""

    source: Path  # absolute host path of the copy it's compared with
    target: str
    owner: str | None
    mode: str | None
    sha256: str
    label: str = "the baseline copy"  # how the report names the host copy


@dataclass(frozen=True)
class Baseline:
    """A loaded baseline: what verification (and later, restoration) works against."""

    profile: str
    manifest_path: Path
    files: list[ManagedFile]
    processes: list[BaselineProcess]
    artifacts: list[str]
    config_dir: Path | None  # the profile's config directory on the host; None for an unknown profile
    config_files: list[ManagedFile]  # every file in it, as copied under CONFIG_TARGET


def load_baseline(profile: str, manifest_path: str | Path | None = None) -> Baseline:
    """Load and validate a profile's baseline manifest, and list the profile's config.

    By default the manifest is the profile's ``config/<profile>/baseline/manifest.json``
    under the repository root (the config tree the lifecycle copies into targets);
    ``manifest_path`` overrides where it is read from, for tests and for developing
    baselines. Every file in the profile's config directory becomes a check of its copy
    under ``/etc/ocmer/config``, with nothing to declare: the lifecycle copies the whole
    directory. With ``manifest_path`` and a profile that isn't known, there is no config
    to compare, so those checks are left out. Raises ``BaselineError`` when the profile
    is unknown (without ``manifest_path``), the manifest is missing or doesn't validate,
    a file's baseline copy is missing or escapes the baseline directory, or the
    profile's config directory is missing.
    """
    config_dir = _profile_config_dir(profile)
    if manifest_path is None:
        if config_dir is None:
            known = ", ".join(sorted(PROFILE_CONFIG_DIRS))
            raise BaselineError(f"unknown profile {profile!r} (known profiles: {known})")
        path = config_dir / "baseline" / MANIFEST_NAME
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
        config_dir=config_dir,
        config_files=_config_files(profile, config_dir),
    )


def _profile_config_dir(profile: str) -> Path | None:
    """The profile's config directory on the host, the one the lifecycle copies; None if unknown."""
    if profile not in PROFILE_CONFIG_DIRS:
        return None
    return Path(settings.compose_file).parent / "config" / PROFILE_CONFIG_DIRS[profile]


def _config_files(profile: str, config_dir: Path | None) -> list[ManagedFile]:
    """Every file in the profile's config directory, as the lifecycle copies it into each target."""
    if config_dir is None:
        return []
    if not config_dir.is_dir():
        raise BaselineError(f"config directory for profile {profile!r} not found: {config_dir}")
    repo_root = Path(settings.compose_file).parent
    return [
        ManagedFile(
            source=source,
            target=f"{CONFIG_TARGET}/{source.relative_to(config_dir).as_posix()}",
            owner=None,
            mode=None,
            sha256=_sha256_file(source),
            label=source.relative_to(repo_root).as_posix(),
        )
        for source in sorted(path for path in config_dir.rglob("*") if path.is_file())
    ]


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


# ---- Inspecting a container (read-only)


def _docker(container: str, args: list[str]) -> str:
    """Run a quick Docker command about one container and answer its output.

    Any failure raises ``RangeOperationError``, like every other Docker call in the
    lifecycle: a non-zero exit, a timeout, or Docker not starting. ``docker exec``
    exits 1 for a missing, paused or stopped container, the same code a command
    inside can exit with, so the scripts run here exit 0 whenever they have looked.
    """
    try:
        result = subprocess.run(
            ["docker", *args],
            capture_output=True,
            text=True,
            timeout=DOCKER_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired as exc:
        raise RangeOperationError(
            f"docker {args[0]} in {container} timed out after {DOCKER_TIMEOUT_SECONDS} seconds"
        ) from exc
    except OSError as exc:
        raise RangeOperationError(f"docker {args[0]} in {container} failed to start: {exc}") from exc
    if result.returncode != 0:
        lines = (result.stderr or "").strip().splitlines()
        reason = lines[0] if lines else f"docker {args[0]} exited with {result.returncode}"
        raise RangeOperationError(f"cannot check container {container}: {reason}")
    return result.stdout


def _docker_exec(container: str, script: str) -> str:
    """Run a shell script inside a container and answer its output; see ``_docker`` for failures."""
    return _docker(container, ["exec", container, "sh", "-c", script])


def _unexpected_answer(container: str, what: str, output: str) -> RangeOperationError:
    return RangeOperationError(
        f"cannot check {what} in container {container}: unexpected answer {output.strip()[:80]!r}"
    )


def _process_snapshot(container: str) -> dict[int, str]:
    """Map PID -> command line for every process except PID 1 and this snapshot's own shell.

    The script reports its own PID first (``self <pid>``), then every process in
    ``/proc``. The glob in ``/proc/[0-9]*/cmdline`` expands before the loop body
    runs, so the children each iteration spawns (``tr``) are never listed. PID 1
    is the container itself (``sleep infinity``). An answer without the ``self``
    line isn't a snapshot, so it raises instead of reading as "no processes".
    """
    script = (
        'echo "self $$"; '
        "for f in /proc/[0-9]*/cmdline; do "
        "pid=${f#/proc/}; pid=${pid%/cmdline}; "
        'printf "%s " "$pid"; '
        "tr '\\000' ' ' < \"$f\" 2>/dev/null; echo; done"
    )
    output = _docker_exec(container, script)
    lines = output.splitlines()
    if not lines or not re.fullmatch(r"self \d+", lines[0].strip()):
        raise _unexpected_answer(container, "processes", output)
    own_pid = lines[0].split()[1]
    snapshot: dict[int, str] = {}
    for line in lines[1:]:
        pid, _, command = line.partition(" ")
        if pid.isdigit() and pid not in ("1", own_pid) and command.strip():
            snapshot[int(pid)] = command.strip()
    return snapshot


def _file_digest(container: str, target: str) -> str | None:
    """sha256 of a regular file inside a container, or None when it is missing."""
    quoted = shlex.quote(target)
    output = _docker_exec(container, f"if [ -f {quoted} ]; then sha256sum {quoted}; else echo missing; fi")
    fields = output.split()
    if fields == ["missing"]:
        return None
    if fields and re.fullmatch(r"[0-9a-f]{64}", fields[0]):
        return fields[0]
    raise _unexpected_answer(container, target, output)


def _file_owner_mode(container: str, target: str) -> tuple[str, str] | None:
    """A regular file's 'owner:group' and octal mode inside a container, or None when missing."""
    quoted = shlex.quote(target)
    output = _docker_exec(
        container, f"if [ -f {quoted} ]; then stat -c '%U:%G %a' {quoted}; else echo missing; fi"
    )
    fields = output.split()
    if fields == ["missing"]:
        return None
    if len(fields) == 2 and ":" in fields[0] and re.fullmatch(r"[0-7]{3,4}", fields[1]):
        return fields[0], fields[1]
    raise _unexpected_answer(container, target, output)


def _glob(container: str, pattern: str) -> list[str]:
    """Paths inside a container matching a pattern; no match is an empty list.

    The pattern comes from the baseline manifest (trusted configuration, like
    the rest of the config tree) and is expanded by the container's shell. A
    pattern that matches nothing stays as written, so only paths that exist are
    listed. As in the shell, ``*`` doesn't match names starting with a dot; the
    filesystem check reports those.
    """
    script = f'for p in {pattern}; do if [ -e "$p" ] || [ -L "$p" ]; then printf "%s\\n" "$p"; fi; done'
    output = _docker_exec(container, script)
    return [line.strip() for line in output.splitlines() if line.strip()]


def _filesystem_changes(container: str) -> list[tuple[str, str]]:
    """Every path added, changed or deleted in a container since its image, as (change, path).

    ``docker diff`` reads the container's own file layer from the host, so it needs
    nothing inside the target. It doesn't see memory-backed folders such as ``/dev/shm``.
    """
    changes = []
    for line in _docker(container, ["diff", container]).splitlines():
        kind, _, path = line.partition(" ")
        if kind in _CHANGE_KINDS and path.startswith("/"):
            changes.append((_CHANGE_KINDS[kind], path))
    return changes


def _copied_config_paths(baseline: Baseline) -> set[str] | None:
    """Every path the lifecycle's config copy adds to a target; None when the profile is unknown."""
    if baseline.config_dir is None:
        return None
    paths = {str(PurePosixPath(CONFIG_TARGET).parent), CONFIG_TARGET}
    paths.update(
        f"{CONFIG_TARGET}/{path.relative_to(baseline.config_dir).as_posix()}"
        for path in baseline.config_dir.rglob("*")
    )
    return paths


def _unexpected_changes(
    changes: list[tuple[str, str]], baseline: Baseline, already_named: list[str]
) -> list[tuple[str, str]]:
    """The file changes a fresh target of the profile doesn't have, each named once.

    A fresh target differs from its image only by the profile config the lifecycle
    copied in, and the folders above it. A changed folder is left out when a change
    inside it is listed, so each change is named at the path that changed. Paths
    another check covers (declared files, and what an artifact check named, with
    anything under it) are left out too: a declared file stays "changed" after it's
    restored, and its content is what counts. When the profile is unknown, whatever
    is under ``/etc/ocmer`` is left out, since what was copied in can't be known.
    """
    listed = {path for _, path in changes}
    folders_above = {str(parent) for path in listed for parent in PurePosixPath(path).parents}
    copied = _copied_config_paths(baseline)
    config_root = str(PurePosixPath(CONFIG_TARGET).parent)
    unexpected = []
    for change, path in changes:
        if path in folders_above:
            continue
        if copied is None and (path == config_root or path.startswith(f"{config_root}/")):
            continue
        if copied is not None and path in copied:
            continue
        if any(path == named or path.startswith(f"{named.rstrip('/')}/") for named in already_named):
            continue
        unexpected.append((change, path))
    return unexpected


# ---- Verification (task 1.6.3)


def _check(check: str, status: str, detail: str | None = None, **fields: object) -> dict:
    return {"check": check, "status": status, "detail": detail, **fields}


def _content_check(container: str, file: ManagedFile, check: str) -> dict:
    """Whether a file in the container is byte-identical to its copy on the host."""
    digest = _file_digest(container, file.target)
    if digest is None:
        return _check(check, "fail", "missing from the target", target=file.target)
    if digest != file.sha256:
        return _check(check, "fail", f"content differs from {file.label}", target=file.target)
    return _check(check, "pass", target=file.target)


def _check_container(baseline: Baseline, container: str) -> dict:
    """Run every baseline check inside one container, read-only, and report them."""
    checks: list[dict] = []

    for file in baseline.files:
        checks.append(_content_check(container, file, "file"))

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

    for file in baseline.config_files:
        checks.append(_content_check(container, file, "config_file"))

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

    named: list[str] = []
    for pattern in baseline.artifacts:
        found = _glob(container, pattern)
        named.extend(found)
        if found:
            checks.append(_check("artifact", "fail", ", ".join(found), pattern=pattern))
        else:
            checks.append(_check("artifact", "pass", pattern=pattern))

    # The definition's other default: nothing else on disk differs from a fresh target.
    covered = [file.target for file in baseline.files] + named
    unexpected = _unexpected_changes(_filesystem_changes(container), baseline, covered)
    if unexpected:
        detail = ", ".join(f"{path} ({change})" for change, path in unexpected[:SHOWN_CHANGES])
        if len(unexpected) > SHOWN_CHANGES:
            detail += f", and {len(unexpected) - SHOWN_CHANGES} more"
        changes = [{"path": path, "change": change} for change, path in unexpected]
        checks.append(_check("filesystem", "fail", detail, changes=changes))
    else:
        checks.append(_check("filesystem", "pass", "nothing else changed since the image"))

    failed = sum(1 for check in checks if check["status"] == "fail")
    return {
        "container": container,
        "status": "dirty" if failed else "clean",
        "checks": checks,
        "passed": len(checks) - failed,
        "failed": failed,
    }


def _status_and_baseline(
    range_id: str,
    lifecycle,
    profile: str | None,
    manifest_path: str | Path | None,
    what: str,
) -> tuple[dict, Baseline]:
    """The range's status report and its loaded baseline, after the checks verify and cleanup share.

    Both need the range's containers, all of them running (in-place work happens
    through ``docker exec``), and the baseline to measure against: the range's
    recorded profile by default, or ``profile``/``manifest_path`` when given
    (tests, baseline development). Raises the same errors both report, with
    ``what`` naming the operation in the messages: ``RangeNotFoundError`` for an
    unknown range, ``RangeOperationError`` when containers aren't running, and
    ``BaselineError`` when the range has no recorded profile and none was given,
    or the manifest is the problem.
    """
    report = lifecycle.status(range_id)
    if not report["containers"]:
        raise RangeNotFoundError(f"range {range_id!r} has no containers to {what}")
    not_running = [c["name"] for c in report["containers"] if c["status"] != "running"]
    if not_running:
        raise RangeOperationError(
            f"cannot {what} containers that are not running: {', '.join(not_running)}; "
            "start the range first"
        )

    resolved_profile = profile or report["profile"]
    if manifest_path is None and resolved_profile == "unknown":
        raise BaselineError(
            f"range {range_id!r} has no recorded profile; pass profile= or manifest_path="
        )
    return report, load_baseline(resolved_profile, manifest_path)


def verify_baseline(
    range_id: str,
    lifecycle=None,
    profile: str | None = None,
    manifest_path: str | Path | None = None,
) -> dict:
    """Check whether an environment's targets currently match the baseline (task 1.6.3).

    Read-only: reports the differences, never fixes them. Every check comes from
    the range's profile baseline manifest (or ``manifest_path``, which overrides
    where it is read from — for tests and baseline development), the profile's
    config and the target image. Raises ``RangeNotFoundError`` for an unknown
    range, ``RangeOperationError`` when a container isn't running, stops during
    the check, or Docker can't be asked, and ``BaselineError`` when the manifest
    itself is the problem. ``lifecycle`` is for tests; by default it's the Docker
    Compose lifecycle.
    """
    if lifecycle is None:
        from ocmer.services.range_lifecycle import DockerComposeRangeLifecycle

        lifecycle = DockerComposeRangeLifecycle()

    _log(logging.INFO, range_id, "verify", "begin")
    try:
        report, baseline = _status_and_baseline(range_id, lifecycle, profile, manifest_path, "verify")
        container_reports = [
            _check_container(baseline, entry["name"]) for entry in report["containers"]
        ]
    except (RangeError, BaselineError) as exc:
        _log(logging.ERROR, range_id, "verify", "failed", error=str(exc).splitlines()[0])
        raise

    passed = sum(entry["passed"] for entry in container_reports)
    failed = sum(entry["failed"] for entry in container_reports)
    status = "clean" if not failed else "dirty"
    _log(logging.INFO, range_id, "verify", "success", status=status, passed=passed, failed=failed)
    return {
        "range_id": range_id,
        "profile": baseline.profile,
        "status": status,
        "containers": container_reports,
        "checks": {"passed": passed, "failed": failed},
        "message": (
            "Environment matches the baseline."
            if not failed
            else f"{failed} check(s) failed; see containers[].checks."
        ),
    }


# ---- In-place cleanup (task 1.6.4)


def _action(action: str, status: str, detail: str | None = None, **fields: object) -> dict:
    return {"action": action, "status": status, "detail": detail, **fields}


def _file_matches(container: str, file: ManagedFile) -> bool:
    """Whether a managed file currently matches its baseline: content, and owner/mode when declared."""
    if _file_digest(container, file.target) != file.sha256:
        return False
    if file.owner is not None or file.mode is not None:
        found = _file_owner_mode(container, file.target)
        if found is None:
            return False
        owner, mode = found
        if file.owner is not None and owner != file.owner:
            return False
        if file.mode is not None and int(mode, 8) != int(file.mode, 8):
            return False
    return True


def _kill_processes(container: str, pids: list[int]) -> None:
    """Kill processes inside a container with SIGKILL.

    SIGKILL can't be caught or ignored, so a scenario process has no chance to
    react; whether each one is really gone is confirmed afterwards, from a fresh
    process snapshot, not from ``kill``'s own exit code: a process that vanished
    on its own mid-flight is gone all the same, and ``kill`` fails only for PIDs
    that no longer exist — so the script exits 0 once it has asked.
    """
    script = "kill -9 " + " ".join(str(pid) for pid in pids) + " 2>/dev/null; true"
    _docker_exec(container, script)


def _delete_paths(container: str, paths: list[str]) -> None:
    """Delete paths inside a container, directories and all: the artifacts patterns' matches."""
    script = "rm -rf -- " + " ".join(shlex.quote(path) for path in paths)
    _docker_exec(container, script)


def _restore_file(container: str, file: ManagedFile) -> None:
    """Copy a managed file's host copy over the live target, then fix the declared owner and mode.

    ``rm -rf`` first, so the target ends up a regular file however the scenario
    left it (missing, a directory, a symlink). ``docker cp`` preserves the host
    copy's owner and mode, as it does for the profile config the lifecycle copies
    in at creation, so an undeclared owner/mode comes out the same as in a fresh
    target; a declared one is fixed after the copy.
    """
    parent = str(PurePosixPath(file.target).parent)
    quoted = shlex.quote(file.target)
    _docker_exec(container, f"mkdir -p {shlex.quote(parent)} && rm -rf {quoted}")
    _docker(container, ["cp", str(file.source), f"{container}:{file.target}"])
    fixes = []
    if file.owner is not None:
        fixes.append(f"chown {shlex.quote(file.owner)} {quoted}")
    if file.mode is not None:
        fixes.append(f"chmod {file.mode} {quoted}")
    if fixes:
        _docker_exec(container, " && ".join(fixes))


def _start_process(container: str, command: str) -> None:
    """Start a declared process inside a container, detached from the exec that starts it.

    Targets run no init beyond ``sleep infinity``, so the baseline's "services"
    are the processes it starts directly. The command runs backgrounded in a
    subshell with its output discarded and stdin closed — the exec returns as
    soon as its shell exits, while the started process is reparented to PID 1
    and keeps running, exactly like a scenario's stray process does. Whether it
    really stays running is confirmed afterwards, from a fresh process
    snapshot, not from the exec's own exit code: a command that can't start or
    exits at once still exits 0 from the shell's point of view.
    """
    _docker_exec(container, f"({command}) >/dev/null 2>&1 </dev/null &")


def _clean_container(baseline: Baseline, container: str) -> dict:
    """Restore a container to its baseline in place: remove or revert scenario-generated state (1.6.4–1.6.6).

    Per the definition's buckets: processes the baseline doesn't declare as
    running are killed, artifact matches are deleted, managed files — declared
    files and the copied profile config — are restored from the host's copies,
    and processes the baseline declares as running are started when missing
    (last, so a restarted process finds its configuration back in place).
    Every action is confirmed by looking again and reported, pass or fail, so
    a failure names what couldn't be fixed. What it deliberately doesn't do:
    touch anything outside the manifest's surface (changes there need the 1.3
    reset).
    """
    actions: list[dict] = []

    # Processes: everything the baseline doesn't declare as running — strays by
    # the definition's default, and expect:absent ones found running — is
    # scenario residue and dies; declared running processes are never touched.
    snapshot = _process_snapshot(container)
    keep = [process.command for process in baseline.processes if process.expect == "running"]
    to_kill = {
        pid: command
        for pid, command in snapshot.items()
        if not any(declared in command for declared in keep)
    }
    if to_kill:
        _kill_processes(container, sorted(to_kill))
        after = _process_snapshot(container)
        for pid, command in sorted(to_kill.items()):
            # A killed process may linger in /proc as a zombie with an empty command
            # line; the snapshot drops those, so only a command still running counts.
            survived = after.get(pid) == command
            absent = next(
                (process for process in baseline.processes
                 if process.expect == "absent" and process.command in command),
                None,
            )
            actions.append(
                _action(
                    "kill_process",
                    "fail" if survived else "pass",
                    "still running after the kill" if survived else None,
                    pid=pid,
                    command=command,
                    **({"name": absent.name} if absent else {}),
                )
            )

    # Artifacts: whatever the patterns match is deleted, directories and all.
    for pattern in baseline.artifacts:
        found = _glob(container, pattern)
        if not found:
            continue
        _delete_paths(container, found)
        remaining = set(_glob(container, pattern))
        for path in found:
            actions.append(
                _action(
                    "delete_artifact",
                    "fail" if path in remaining else "pass",
                    "still present after the deletion" if path in remaining else None,
                    path=path,
                    pattern=pattern,
                )
            )

    # Managed files: modified or missing ones are restored from the host's
    # copies — declared files from the profile's baseline/, the copied profile
    # config from config/<profile>/ — then re-read to confirm.
    for file in [*baseline.files, *baseline.config_files]:
        if _file_matches(container, file):
            continue
        _restore_file(container, file)
        ok = _file_matches(container, file)
        detail = None
        if not ok:
            digest = _file_digest(container, file.target)
            if digest is None:
                detail = "missing from the target after restoring"
            elif digest != file.sha256:
                detail = "content still differs from the copy on the host"
            else:
                detail = "owner/mode still differ from what's declared"
        actions.append(
            _action("restore_file", "fail" if not ok else "pass", detail,
                    target=file.target, source=str(file.source))
        )

    # Services: declared expect:running processes that aren't running are
    # started, last, so a restarted process finds its configuration back in
    # place. Running ones are left alone — no restart, no duplicate.
    snapshot = _process_snapshot(container)
    missing = [
        process for process in baseline.processes
        if process.expect == "running"
        and not any(process.command in command for command in snapshot.values())
    ]
    for process in missing:
        _start_process(container, process.command)
    if missing:
        after = _process_snapshot(container)
        for process in missing:
            started = any(process.command in command for command in after.values())
            actions.append(
                _action(
                    "start_process",
                    "fail" if not started else "pass",
                    "still not running after starting it" if not started else None,
                    name=process.name,
                    command=process.command,
                )
            )

    failed = sum(1 for action in actions if action["status"] == "fail")
    return {
        "container": container,
        "status": "failed" if failed else "cleaned",
        "actions": actions,
        "passed": len(actions) - failed,
        "failed": failed,
    }


def cleanup_range(
    range_id: str,
    lifecycle=None,
    profile: str | None = None,
    manifest_path: str | Path | None = None,
) -> dict:
    """Restore an environment to its baseline in place, without destroying the target (1.6.4–1.6.7).

    The in-place counterpart of the 1.3 reset: the same containers, the same
    network, still running. Per container it kills every process the baseline
    doesn't declare as running (stray processes and ``expect: absent`` ones
    found running), deletes whatever matches the manifest's artifact patterns,
    restores modified or missing managed files and profile config copies from
    the host's baseline and config directories, and starts the processes the
    baseline declares as running when they're missing. Left alone: changes
    outside the manifest's surface (the 1.3 reset's job). Verification is the
    final phase (1.6.7): the same read-only checks as ``verify_baseline``
    re-run on the cleaned targets, so ``verified`` in the report answers
    whether the cleanup succeeded from the ground truth, and
    ``verification`` carries the full check results. Everything — every
    action, pass or fail, and the outcome — goes on the janitor's log trail
    (1.6.8).

    Idempotent: cleaning an already-clean environment does nothing and reports
    ``cleaned``. Every action is confirmed by looking again; a failed action is
    reported (``status: "failed"``), not hidden, and the environment is left as
    it is — recoverable by running the cleanup again or by the 1.3 reset.
    Raises the same errors as ``verify_baseline`` (``RangeNotFoundError``,
    ``RangeOperationError``, ``BaselineError``); ``lifecycle`` is for tests.
    """
    if lifecycle is None:
        from ocmer.services.range_lifecycle import DockerComposeRangeLifecycle

        lifecycle = DockerComposeRangeLifecycle()

    _log(logging.INFO, range_id, "janitor", "begin")
    try:
        report, baseline = _status_and_baseline(range_id, lifecycle, profile, manifest_path, "clean")
        container_reports = [
            _clean_container(baseline, entry["name"]) for entry in report["containers"]
        ]
    except (RangeError, BaselineError) as exc:
        _log(logging.ERROR, range_id, "janitor", "failed", error=str(exc).splitlines()[0])
        raise

    # Every action, pass or fail, goes on the trail (task 1.6.8).
    for entry in container_reports:
        for action in entry["actions"]:
            _log(
                logging.WARNING if action["status"] == "fail" else logging.INFO,
                range_id, "janitor", "action", container=entry["container"], **action,
            )

    # Verification as the cleanup's final phase (task 1.6.7): the same
    # read-only checks as verify_baseline, re-run on the cleaned targets, so
    # the report answers whether the cleanup succeeded from the ground truth
    # rather than from the actions' own confirmations.
    verification = [
        _check_container(baseline, entry["name"]) for entry in report["containers"]
    ]
    v_passed = sum(entry["passed"] for entry in verification)
    v_failed = sum(entry["failed"] for entry in verification)
    verified = not v_failed
    _log(logging.INFO, range_id, "janitor", "success", phase="verify",
         status="clean" if verified else "dirty", passed=v_passed, failed=v_failed)

    passed = sum(entry["passed"] for entry in container_reports)
    failed = sum(entry["failed"] for entry in container_reports)
    status = "failed" if failed else "cleaned"
    if failed:
        message = f"{failed} action(s) failed; see containers[].actions."
    elif v_failed:
        message = (
            f"{v_failed} check(s) still fail after the cleanup — see "
            "verification.containers[].checks; what's outside the manifest's "
            "surface needs the 1.3 reset."
        )
    elif passed:
        message = f"{passed} action(s) done in place; verified clean — the targets keep running."
    else:
        message = "Nothing to clean: the environment already matches the baseline."

    if status == "cleaned" and verified:
        _log(logging.INFO, range_id, "janitor", "success",
             status=status, verified="true", actions=passed)
    else:
        _log(logging.ERROR, range_id, "janitor", "failed",
             status=status, verified="true" if verified else "false", actions=passed,
             failed_actions=failed, failed_checks=v_failed)
    return {
        "range_id": range_id,
        "profile": baseline.profile,
        "status": status,
        "verified": verified,
        "containers": container_reports,
        "actions": {"passed": passed, "failed": failed},
        "verification": {
            "status": "clean" if verified else "dirty",
            "containers": verification,
            "checks": {"passed": v_passed, "failed": v_failed},
        },
        "message": message,
    }

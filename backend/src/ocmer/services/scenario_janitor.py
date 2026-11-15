"""The Scenario Janitor: restore an environment to its baseline in place (story 1.6).

Task 1.6.3 implements **baseline verification** — checking whether a target
currently matches the defined baseline — and nothing else yet. Verification is
read-only: it inspects files, processes and artifacts inside the running
containers through ``docker exec``, and each container's file changes through
``docker diff``, and reports the differences; it never modifies anything. The
in-place cleanup, the restore phases and the janitor pipeline (tasks 1.6.4+)
are not implemented yet; until then, the 1.3 reset (``reset_range.py``) is what
cleans a dirty environment.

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
    RangeNotFoundError,
    RangeOperationError,
)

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

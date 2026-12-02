"""Target-environment lifecycle service.

Task 1.2.1 defined the ``RangeLifecycle`` contract below. This module also
provides ``DockerComposeRangeLifecycle``, which implements environment
creation by driving Docker Compose from code (no manual docker commands):

- Each logical range maps to its own Compose project named
  ``ocmer-<range_id>``, so the containers and networks of separate ranges
  never mix and lifecycle operations stay isolated to one range.
- Each range gets its own internal bridge network named
  ``ocmer-<range_id>-network``.
- Creation uses ``docker compose up --no-start`` so target containers are
  created but not started, matching the contract. The targets' image is
  their target type's (1.8.1), built with ``docker build`` from its folder
  under docker/ only when this computer doesn't have it.
- The profile's config is copied into each target with ``docker cp``
  before it starts, rather than mounted. ``compose.lifecycle.yaml`` removes
  ``compose.yaml``'s config mount for lifecycle commands, because a mount
  requested from inside a container (the backend, using the host's Docker
  socket) is looked up in Docker's own file system and comes up empty.

``start``, ``stop`` and ``destroy`` are implemented (``start``/``stop`` act
on the range's existing containers with ``docker start`` / ``docker stop``;
``destroy`` force-removes the containers and the range's network with
``docker rm`` / ``docker network rm``). The full lifecycle is available.

Task 1.2.4 adds state tracking: every lifecycle operation updates a range
registry (``data/ranges.json``) recording what Docker cannot (profile,
replicas, timestamps), and the ``status``/``list`` query methods merge that
registry with live Docker inspection to report the active environment and
its resources. Docker remains the source of truth for runtime state.

Task 1.2.6 adds failure handling so operations cannot leave the system in an
undefined state: a failed ``create`` rolls back partially created resources,
a failed ``start`` returns the range to its stopped state, and ``destroy``
is best-effort with an actionable report of anything it could not remove.

Task 1.2.7 adds logging: every lifecycle operation, failure, and rollback is
logged through the ``ocmer.lifecycle`` logger with the environment identifier
(``range_id``) and operation details in every entry. Call
``setup_lifecycle_logging()`` to log to the console and to
``data/lifecycle.log``.

Task 1.3.1 adds ``reset``: a coordinated stop, teardown, and recreation
that returns an environment to its starting state with its original
configuration. Running containers are stopped gracefully before
destruction (task 1.3.2). With ``start=True`` the recreated environment
is also started, leaving it running (task 1.3.5); by default it ends
created, not started. Like ``status``/``list``, it is an extension on
the implementation class, not part of the four-operation protocol.

Task 1.4.3 adds ``verify_teardown``: a post-teardown check that reports
containers still carrying the range's Compose project label (1.4.3) and
the range's network by its exact name (1.4.4), so failed cleanup cannot
pass unnoticed. It only reports — removing residue stays with
``destroy`` or the operator. Also an implementation extension.

Story 1.5 adds ``kill``: the kill switch's environment half, an instant
best-effort teardown. Unlike ``destroy`` it has no stop step, tries each
Docker call once at the quick time limit, never requires the environment
to exist, and tolerates leftovers — reporting them through the teardown
check instead of failing. ``ocmer.services.kill_switch`` and
``scripts/kill_run.py`` use it; also an implementation extension.

``check_network_health`` verifies container-to-container communication on
a range's internal network by pinging every pair of running targets, and
the tool container from each target (skipped when fewer than two
containers run). ``scripts/start_range.py`` runs it after a successful
start so the result is logged as a lifecycle event (``op=network_health``).
Also an implementation extension.

Task 2.6.2 adds the tool container: ``create`` with a ``tool_image``
(any Docker image, downloaded when this computer doesn't have it) also
creates one container from that image, the compose.yaml ``tool``
service, on the range's internal network and in its Compose project. So
``start``, ``stop``, ``destroy``, ``kill`` and ``verify_teardown`` handle
it with the targets, and it never reaches the internet, the host or the
OCMER backend and database. It waits with ``sleep infinity`` for
scenario steps to run in it. The profile's config goes to the targets
only, and ``status``/``start`` give each container a ``role``: ``target``
or ``tool``.

Task 1.8.1 adds target types (``ocmer.services.target_types``): ``create``
takes a ``target_type``, the key a scenario names as its ``target_template``,
linux-basic by default. The type says which image the targets are created
from and the folder it's built from, where each profile's config is, which
Compose service the targets are and what they can do, so this module isn't
written for one kind of target. An unknown type, or an operation the type
can't do (a tool container, several replicas), is refused with
``InvalidRangeError`` before anything is created. The registry records a
range's type when it isn't linux-basic, so ``reset`` recreates it as it was,
and ``create``, ``start`` and ``status`` report it.

Every Docker call has a time limit (task 5.4.5), so a Docker that stops
responding can't hang an operation: a call that times out counts as any
other failed Docker call.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable
from contextlib import suppress
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol

from ocmer.api.schemas.scenarios import TOOL_IMAGE_MAX, TOOL_IMAGE_PATTERN
from ocmer.config import settings
from ocmer.services import target_types
from ocmer.services.target_types import DEFAULT_TARGET_TYPE, TargetType, TargetTypeError

logger = logging.getLogger("ocmer.lifecycle")

LOG_FILE_NAME = "lifecycle.log"
"""Name of the lifecycle log file inside the data directory."""


def setup_ocmer_logging(
    logger: logging.Logger,
    level: int = logging.INFO,
    log_file: str | Path | None = None,
    file_name: str = LOG_FILE_NAME,
) -> Path | None:
    """Configure an OCMER service logger the established way.

    Installs a console handler (stderr, so script JSON output on stdout
    stays pipeable) and a file handler. The log file defaults to
    ``<OCMER_DATA_DIR>/<file_name>``, which is gitignored runtime data.
    Returns the log file path, or ``None`` when the file could not be
    opened (console logging still works). Safe to call more than once per
    process and per logger.
    """
    logger.setLevel(level)
    if not logger.handlers:
        console = logging.StreamHandler()
        console.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
        logger.addHandler(console)
        logger.propagate = False

    path = Path(log_file) if log_file is not None else Path(settings.data_dir) / file_name
    has_file_handler = any(isinstance(h, logging.FileHandler) for h in logger.handlers)
    if has_file_handler:
        return path
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        file_handler = logging.FileHandler(path, encoding="utf-8")
        file_handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        logger.addHandler(file_handler)
    except OSError as exc:
        with suppress(Exception):
            logger.warning(
                "op=logging event=file_handler_failed path=%s error=%s", path, exc
            )
        return None
    return path


def setup_lifecycle_logging(
    level: int = logging.INFO,
    log_file: str | Path | None = None,
) -> Path | None:
    """Configure lifecycle logging (task 1.2.7).

    Installs a console handler (stderr, so script JSON output on stdout
    stays pipeable) and a file handler. The log file defaults to
    ``<OCMER_DATA_DIR>/lifecycle.log``, which is gitignored runtime data.
    Returns the log file path, or ``None`` when the file could not be
    opened (console logging still works). Safe to call more than once per
    process.
    """
    return setup_ocmer_logging(logger, level, log_file)

COMPOSE_SERVICE = "linux-target"
"""Service name of the Linux target in compose.yaml, which the Linux target types use (TargetType.service)."""

TOOL_SERVICE = "tool"
"""Service name of the tool container in compose.yaml (2.6.2).

It belongs to the Compose profile of the same name, so it's only created for a range with a tool image.
"""

TARGET_ROLE = "target"
TOOL_ROLE = "tool"
"""What a container is to its range, as status and start report it: one of the targets, or the tool container."""

LIFECYCLE_COMPOSE_OVERRIDE = "compose.lifecycle.yaml"
"""Compose file added on top of compose.yaml for lifecycle commands, next to it.

It removes compose.yaml's config mount; ``create`` copies the config in instead.
"""

PROJECT_PREFIX = "ocmer"
"""Compose project names are ``<PROJECT_PREFIX>-<range_id>``."""

PROFILE_CONFIG_DIRS = dict(target_types.LINUX_PROFILES)
"""The profiles a range can have: profile -> its folder under the target type's config folder.

Every target type has these same profiles (1.8.1; a test keeps them so), so the scenario format's
Profile list is the same whatever the target. For linux-basic the folders are config/default and
config/lab.
"""

_RANGE_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]*$")

_TOOL_IMAGE_PATTERN = re.compile(TOOL_IMAGE_PATTERN)


def _is_image_name(value: object) -> bool:
    """Whether a value is a Docker image name, by the scenario format's rule for a tool image (2.6.2).

    Checked before the name reaches Docker, so it can't be read as one of Docker's options.
    """
    return (
        isinstance(value, str)
        and len(value) <= TOOL_IMAGE_MAX
        and _TOOL_IMAGE_PATTERN.fullmatch(value) is not None
    )

_STOPPED_STATES = frozenset({"exited", "created"})
"""Docker container states that count as stopped for lifecycle purposes.

``created`` is included because a created-but-never-started container is
already stopped from the range's point of view.
"""


_ROLLBACK_ATTEMPTS = 3
"""Removal attempts per resource during a failed-create rollback."""

_ROLLBACK_RETRY_SECONDS = 1.0
"""Delay between rollback attempts; compose can hold failed resources in a
transient ``marked for removal`` state right after an error."""

DOCKER_TIMEOUT_SECONDS = 10
"""Time limit for a quick Docker call: a lookup, or force-removing containers or a network.

These normally take under a second. Killing a run only makes quick calls, and a
removal that ran out of time isn't tried again (``kill`` reports it, and
``ocmer.services.kill_switch`` stops there). So if Docker stops responding, a kill
ends within about 40 seconds, inside ``ocmer.db.runs.STALE_KILL_SECONDS``, after
which another request may take it over.
"""

TIMED_OUT = 124
"""The return code ``_run`` gives a best-effort call that ran out of time."""

_REGISTRY_REPLACE_ATTEMPTS = 5
"""Tries at swapping in a new registry file. On Windows the swap fails while
another process has the file open, which lasts only a moment."""

_REGISTRY_REPLACE_RETRY_SECONDS = 0.05

DOCKER_SLOW_TIMEOUT_SECONDS = 120
"""Time limit for a call that waits on containers: start, stop, cp or compose up.

``docker stop`` alone normally waits 10 seconds for the targets to shut down.
"""

DOCKER_BUILD_TIMEOUT_SECONDS = 1800
"""Time limit for building the target image."""

DOCKER_PULL_TIMEOUT_SECONDS = 600
"""Time limit for downloading a tool image this computer doesn't have yet (2.6.2)."""


def _utcnow() -> str:
    """UTC timestamp for registry entries, ISO 8601 format."""
    return datetime.now(timezone.utc).isoformat()


def _report_state(docker_state: str) -> str:
    """Map a Docker container state to the status wording used in responses."""
    if docker_state == "running":
        return "running"
    if docker_state == "exited":
        return "stopped"
    return docker_state


def _failure_hint(detail: str) -> str:
    """Best-effort actionable hint for common Docker failure causes."""
    lowered = detail.lower()
    if "could not be found" in lowered and "wsl" in lowered:
        return " Hint: the Docker daemon appears to be unreachable; is Docker Desktop running?"
    if "pull access denied" in lowered or "unable to find image" in lowered or "manifest unknown" in lowered:
        return " Hint: the target image is missing; build it with ./build.ps1 (or fix OCMER_TARGET_IMAGE)."
    if "executable file not found" in lowered:
        return (
            " Hint: the tool container waits with sleep infinity, so its image needs sleep (and sh, to run"
            " steps); choose another tool image."
        )
    if "network not found" in lowered:
        return " Hint: the range's network was removed outside the lifecycle; destroy and recreate the range."
    if "active endpoints" in lowered or "has active endpoints" in lowered:
        return " Hint: something outside the range is still attached to its network; disconnect it first."
    return ""


class RangeError(Exception):
    """Base class for range lifecycle failures."""


class InvalidRangeError(RangeError):
    """The request was invalid (bad range_id, profile or replica count)."""


class DuplicateRangeError(RangeError):
    """A range with the requested range_id already exists."""


class RangeNotFoundError(RangeError):
    """No range exists with the requested range_id."""


class RangeOperationError(RangeError):
    """A Docker operation required by the lifecycle request failed."""


class RangeLifecycle(Protocol):
    """Interface for managing target environment lifecycles."""

    def create(
        self,
        range_id: str,
        profile: str = "baseline",
        replicas: int = 1,
        tool_image: str | None = None,
        target_type: str = DEFAULT_TARGET_TYPE,
    ) -> dict:
        """Create an environment of this target type without starting its targets, and its tool container when there's a tool image."""
        ...

    def start(self, range_id: str) -> dict:
        """Start a previously created or stopped environment."""
        ...

    def stop(self, range_id: str) -> dict:
        """Stop an environment while preserving its containers."""
        ...

    def destroy(self, range_id: str) -> dict:
        """Remove an environment and its managed resources."""
        ...


class DockerComposeRangeLifecycle:
    """``RangeLifecycle`` implementation backed by Docker Compose.

    Every range is a distinct Compose project (``ocmer-<range_id>``) built
    from the repository's compose.yaml target template, so ranges are
    isolated from each other and from any manually started Compose
    projects such as the plain ``ocmer`` project used by scale.ps1.
    """

    def __init__(self, compose_file: str | Path | None = None) -> None:
        self._compose_file = Path(compose_file) if compose_file else Path(settings.compose_file)
        if not self._compose_file.is_file():
            raise RangeOperationError(f"Compose file not found: {self._compose_file}")
        self._repo_root = self._compose_file.parent
        self._compose_override = self._repo_root / LIFECYCLE_COMPOSE_OVERRIDE
        if not self._compose_override.is_file():
            raise RangeOperationError(f"Compose file not found: {self._compose_override}")
        self._registry_path = Path(settings.data_dir) / "ranges.json"

    def _log(self, level: int, range_id: str, op: str, event: str, **fields: object) -> None:
        """Emit a log entry that always carries the environment identifier."""
        parts = [f"range_id={range_id}", f"op={op}", f"event={event}"]
        parts += [f"{key}={value}" for key, value in fields.items() if value is not None]
        logger.log(level, " ".join(parts))

    def _run_logged(self, op: str, range_id: str, operation: Callable[[], dict], **fields: object) -> dict:
        """Run a lifecycle operation, logging begin/success/failed (task 1.2.7).

        Every entry includes the environment identifier. Failures log the
        first line of the error (the summary, not the Docker traceback).
        """
        self._log(logging.INFO, range_id, op, "begin", **fields)
        try:
            result = operation()
        except RangeError as exc:
            self._log(logging.ERROR, range_id, op, "failed", error=str(exc).splitlines()[0])
            raise
        self._log(logging.INFO, range_id, op, "success", status=result.get("status"))
        return result

    def create(
        self,
        range_id: str,
        profile: str = "baseline",
        replicas: int = 1,
        tool_image: str | None = None,
        target_type: str = DEFAULT_TARGET_TYPE,
    ) -> dict:
        """Create an environment without starting its targets.

        The targets are of ``target_type`` (1.8.1), the key a scenario
        names as its target_template. Builds that type's image from its
        folder under docker/ if it is missing, then creates ``replicas``
        target containers on a dedicated internal network and copies the
        type's config for the profile into each of them. With a
        ``tool_image`` (2.6.2), any Docker image, it also creates the
        range's tool container from it, on the same network, first
        downloading the image if this computer doesn't have it.
        Raises ``InvalidRangeError`` for a bad range_id, unknown target
        type or profile, replica count below 1, a tool image that isn't a
        Docker image name, or a tool container or several replicas the
        target type can't have, ``DuplicateRangeError`` if the range
        already exists, and ``RangeOperationError`` when a Docker operation
        fails, including an image that can't be built or downloaded.
        """
        return self._run_logged(
            "create",
            range_id,
            lambda: self._create(
                range_id, profile=profile, replicas=replicas, tool_image=tool_image, target_type=target_type
            ),
            target_type=target_type,
            profile=profile,
            replicas=replicas,
            tool_image=tool_image,
        )

    def _create(
        self,
        range_id: str,
        profile: str = "baseline",
        replicas: int = 1,
        tool_image: str | None = None,
        target_type: str = DEFAULT_TARGET_TYPE,
    ) -> dict:
        """Implementation of create(); logging is handled by the public method."""
        target = self._target_type(target_type)
        project = self._validate_new_range(range_id, profile, replicas, tool_image, target)
        network = f"{project}-network"
        env = self._compose_env(project, profile, network, tool_image, target)

        # Before anything of the range exists, so a failed build or download has nothing to roll back.
        self._ensure_image(range_id, target)
        if tool_image is not None:
            self._pull_tool_image(range_id, tool_image)

        try:
            self._compose(
                project,
                env,
                "up",
                "--no-start",
                "--scale",
                f"{target.service}={replicas}",
            )
            # Inside the try, so a failed copy is rolled back like a failed creation. The config is the
            # targets'; the tool container is the tool's image as it is.
            roles = self._list_container_roles(project)
            self._copy_profile_config(
                target, profile, sorted(name for name, role in roles.items() if role == TARGET_ROLE)
            )
        except RangeOperationError as exc:
            leftovers = self._rollback_failed_create(project, network)
            self._log(
                logging.WARNING,
                range_id,
                "create",
                "rolled_back",
                project=project,
                network=network,
                leftovers="; ".join(leftovers) if leftovers else "none",
            )
            raise RangeOperationError(
                f"creation of range {range_id!r} failed and was rolled back; "
                + (
                    "no resources were left behind."
                    if not leftovers
                    else f"resources that could not be removed: {', '.join(leftovers)}."
                )
                + " Fix the cause and retry creation."
                + _failure_hint(str(exc))
                + f" Original failure:\n{exc}"
            ) from exc

        containers = self._list_containers(project)
        tool_container = next((name for name, role in sorted(roles.items()) if role == TOOL_ROLE), None)
        # Only a range with a tool records one, and only a range whose type isn't the default records
        # its type, so the registry entries of other ranges stay as they were. An entry without a type
        # is the default's, as every range before 1.8.1 was.
        tool_entry = {"tool_image": tool_image} if tool_image is not None else {}
        type_entry = {"target_type": target.key} if target.key != DEFAULT_TARGET_TYPE else {}
        self._record_range(
            range_id, project=project, profile=profile, replicas=replicas, **type_entry, **tool_entry
        )
        return {
            "range_id": range_id,
            "status": "created",
            "target_type": target.key,
            "profile": profile,
            "replicas": replicas,
            "tool_image": tool_image,
            "containers": containers,
            "tool_container": tool_container,
            "network": network,
            "message": (
                "Environment created successfully. Targets are created but not started"
                + (", and so is the tool container." if tool_container else ".")
            ),
        }

    def _ensure_image(self, range_id: str, target: TargetType) -> None:
        """Build the target type's image if this computer doesn't have it (1.8.1).

        It's built with docker build from the type's folder under docker/, after the image of the type
        it's built on (TargetType.base), which goes to the build as BASE_IMAGE. Building can download
        packages, so it needs this computer to reach the internet; the targets never do. Raises
        RangeOperationError, before anything of the range exists, when the image can't be built.
        """
        if self._image_exists(target.image):
            return
        build_args: list[str] = []
        if target.base is not None:
            base = self._target_type(target.base)
            self._ensure_image(range_id, base)
            build_args = ["--build-arg", f"BASE_IMAGE={base.image}"]
        context = self._repo_root / target.build_context
        self._log(
            logging.INFO, range_id, "create", "building_image", image=target.image, target_type=target.key
        )
        try:
            self._run(
                ["docker", "build", *build_args, "-t", target.image, str(context)],
                timeout=DOCKER_BUILD_TIMEOUT_SECONDS,
            )
        except RangeOperationError as exc:
            raise RangeOperationError(
                f"creation of range {range_id!r} failed before anything was created: the {target.key} "
                f"target image {target.image!r} isn't on this computer and couldn't be built from "
                f"{target.build_context}. Check that Docker is running and that this computer can reach "
                "the internet to download the image's packages, or build it with ./build.ps1. "
                f"Original failure:\n{exc}"
            ) from exc

    def _pull_tool_image(self, range_id: str, image: str) -> None:
        """Download the tool image if this computer doesn't have it yet (2.6.2).

        Only the download reaches the image's registry; the tool container itself is only ever on the
        range's internal network.
        """
        if self._image_exists(image):
            return
        self._log(logging.INFO, range_id, "create", "pulling_tool_image", image=image)
        try:
            self._run(["docker", "pull", image], timeout=DOCKER_PULL_TIMEOUT_SECONDS)
        except RangeOperationError as exc:
            raise RangeOperationError(
                f"creation of range {range_id!r} failed before anything was created: its tool image "
                f"{image!r} isn't on this computer and couldn't be downloaded. Check the image's name, "
                "that this computer can reach its registry, and, for a private image, that Docker is "
                f"signed in to it (docker login). Original failure:\n{exc}"
            ) from exc

    def start(self, range_id: str) -> dict:
        """Start a previously created or stopped environment.

        Starts every target container belonging to the range's Compose
        project. Uses ``docker start`` on the existing containers rather
        than ``docker compose up`` because Compose re-reads the repository
        ``.env``, whose ``TARGET_NETWORK`` differs from the range's
        per-range network, and would try to recreate the containers.

        Starting an already-running range is a no-op that returns the same
        response with an ``already running`` message. Raises
        ``InvalidRangeError`` for a bad range_id, ``RangeNotFoundError``
        when the range does not exist, and ``RangeOperationError`` when
        Docker fails to start a container or any container is not
        running afterwards.
        """
        return self._run_logged("start", range_id, lambda: self._start(range_id))

    def _start(self, range_id: str) -> dict:
        """Implementation of start(); logging is handled by the public method."""
        project = self._project_for_existing_range(range_id)
        containers = self._list_containers(project)
        if not containers:
            raise RangeNotFoundError(f"no range with range_id {range_id!r} exists")

        already_running = all(
            state == "running" for state in self._list_container_states(project).values()
        )
        if not already_running:
            try:
                self._run(["docker", "start", *containers], timeout=DOCKER_SLOW_TIMEOUT_SECONDS)
            except RangeOperationError as exc:
                states = self._rollback_failed_start(project)
                self._log(
                    logging.WARNING,
                    range_id,
                    "start",
                    "rolled_back",
                    project=project,
                    states="; ".join(f"{n}={s}" for n, s in sorted(states.items())),
                )
                raise RangeOperationError(
                    f"startup of range {range_id!r} failed; the range was rolled back "
                    f"to a stopped state (container states: {states}). "
                    "Fix the cause and retry with start."
                    + _failure_hint(str(exc))
                    + f" Original failure:\n{exc}"
                ) from exc

        statuses = dict(self._list_container_states(project))
        roles = self._list_container_roles(project)
        not_running = {name: state for name, state in statuses.items() if state != "running"}
        if not_running:
            tool_stopped = any(roles.get(name) == TOOL_ROLE for name in not_running)
            raise RangeOperationError(
                f"range {range_id!r} failed to start; container states: {statuses}. "
                "Containers that exit immediately are a target-image problem, not a "
                "lifecycle problem"
                + (
                    " (the tool container waits with sleep infinity, so its image needs sleep)"
                    if tool_stopped
                    else ""
                )
                + "; inspect a container's logs with "
                f"docker logs {next(iter(not_running))}."
            )

        if not already_running:
            self._stamp_range(range_id, "last_started_at")

        entry = self._load_registry().get("ranges", {}).get(range_id)
        return {
            "range_id": range_id,
            "status": "running",
            # What the step runner reads to run a command in the targets (1.8.1).
            "target_type": self._recorded_target_type(entry),
            "containers": [
                {"name": name, "status": "running", "role": roles.get(name, TARGET_ROLE)}
                for name in sorted(statuses)
            ],
            "message": (
                "Environment is already running."
                if already_running
                else "Environment started successfully."
            ),
        }

    def stop(self, range_id: str) -> dict:
        """Stop an environment while preserving its containers.

        Stops every running target container of the range's Compose project
        with ``docker stop``. Containers are preserved (Docker state
        ``exited``) and the range can be started again with ``start()``;
        the range's network is left in place. Created-but-never-started
        containers count as stopped.

        Stopping an already-stopped range is a no-op that returns the same
        response with an ``already stopped`` message. Raises
        ``InvalidRangeError`` for a bad range_id, ``RangeNotFoundError``
        when the range does not exist, and ``RangeOperationError`` when
        Docker fails to stop a container or any container is still not
        stopped afterwards.
        """
        return self._run_logged("stop", range_id, lambda: self._stop(range_id))

    def _stop(self, range_id: str) -> dict:
        """Implementation of stop(); logging is handled by the public method."""
        project = self._project_for_existing_range(range_id)
        states = dict(self._list_container_states(project))
        if not states:
            raise RangeNotFoundError(f"no range with range_id {range_id!r} exists")

        already_stopped = all(state in _STOPPED_STATES for state in states.values())
        running = sorted(name for name, state in states.items() if state == "running")
        if running:
            self._run(["docker", "stop", *running], timeout=DOCKER_SLOW_TIMEOUT_SECONDS)

        states = dict(self._list_container_states(project))
        not_stopped = {
            name: state for name, state in states.items() if state not in _STOPPED_STATES
        }
        if not_stopped:
            raise RangeOperationError(
                f"range {range_id!r} failed to stop; container states: {states}"
            )

        if not already_stopped:
            self._stamp_range(range_id, "last_stopped_at")

        return {
            "range_id": range_id,
            "status": "stopped",
            "containers": [{"name": name, "status": "stopped"} for name in sorted(states)],
            "message": (
                "Environment is already stopped."
                if already_stopped
                else "Environment stopped successfully. Containers are preserved."
            ),
        }

    def destroy(self, range_id: str) -> dict:
        """Remove an environment and its managed resources.

        Force-removes every target container of the range's Compose project
        and the range's network, regardless of whether the containers are
        running, stopped or merely created. Direct ``docker`` commands are
        used instead of ``docker compose down`` because Compose would resolve
        the repository ``.env`` (whose ``TARGET_NETWORK`` names a different
        network) and could remove the wrong network.

        The target image is deliberately **not** removed: it is the shared
        Linux target template, not a per-range resource, and is reused by
        other ranges. Destroyed resources cannot be recovered; unlike
        ``stop``, a destroyed range cannot be started again and must be
        recreated with ``create()``.

        A range is considered to exist while it has containers or a network;
        destroying an already-destroyed range raises ``RangeNotFoundError``.
        Also raises ``InvalidRangeError`` for a bad range_id and
        ``RangeOperationError`` when Docker fails or resources remain
        afterwards.
        """
        return self._run_logged("destroy", range_id, lambda: self._destroy(range_id))

    def _destroy(self, range_id: str) -> dict:
        """Implementation of destroy(); logging is handled by the public method."""
        project = self._project_for_existing_range(range_id)
        network = f"{project}-network"
        containers = self._list_containers(project)
        network_exists = self._network_exists(network)
        if not containers and not network_exists:
            raise RangeNotFoundError(f"no range with range_id {range_id!r} exists")

        failures: list[str] = []
        if containers:
            try:
                self._run(["docker", "rm", "-f", *containers])
            except RangeOperationError as exc:
                failures.append(str(exc))
        if network_exists:
            try:
                self._run(["docker", "network", "rm", network])
            except RangeOperationError as exc:
                failures.append(str(exc))

        remaining = self._list_containers(project)
        network_remaining = self._network_exists(network)
        if remaining or network_remaining:
            fixes = []
            if remaining:
                fixes.append(f"docker rm -f {' '.join(remaining)}")
            if network_remaining:
                fixes.append(f"docker network rm {network}")
            raise RangeOperationError(
                f"destruction of range {range_id!r} was incomplete. "
                + (f"Remaining containers: {remaining}. " if remaining else "")
                + (f"Network {network!r} still exists. " if network_remaining else "")
                + "Run destroy again after resolving the cause, or remove the "
                "remaining resources manually:\n  "
                + "\n  ".join(fixes)
                + _failure_hint("\n".join(failures))
                + ("\nUnderlying failures:\n" + "\n".join(failures) if failures else "")
            )

        self._remove_range_record(range_id)

        return {
            "range_id": range_id,
            "status": "destroyed",
            "removed_containers": containers,
            "removed_network": network,
            "message": "Environment destroyed successfully.",
        }

    def reset(self, range_id: str, start: bool = False) -> dict:
        """Reset an environment to its starting state (tasks 1.3.1, 1.3.5).

        Coordinates a full reset of the range, reusing the configuration
        recorded in the registry — the same target type, ``profile`` and
        ``replica`` count as before. Running containers are first **stopped
        gracefully** (task 1.3.2) before being removed, so targets get
        a chance to shut down cleanly instead of being force-killed.
        The old resources are then torn down (task 1.3.3) and a new
        environment is recreated from the original Linux target
        template with the recorded configuration (task 1.3.4), so
        anything an attack changed inside the targets (filesystem,
        running processes) is gone.

        With ``start=False`` (the default) the range ends in the
        ``created`` state — containers exist but are not started, the
        same as a fresh ``create()``. With ``start=True`` (task 1.3.5)
        the recreated containers are also started, leaving the range
        ``running``.

        The recorded configuration is validated **before** anything is
        touched, so a stale profile or replica count fails with
        ``InvalidRangeError`` and the range untouched. Raises
        ``InvalidRangeError`` for a bad range_id or invalid recorded
        settings, ``RangeNotFoundError`` when the range does not exist,
        and ``RangeOperationError`` when the stop, the teardown, the
        recreation, or (with ``start=True``) the startup fails. A
        failed stop aborts **before** any teardown, leaving the range
        intact in its actual (possibly partially stopped) state. A
        failed teardown leaves the same best-effort state as a failed
        ``destroy`` (see its docstring). A failed recreation happens
        only after a successful teardown, so the range no longer
        exists, nothing is left behind (create rolls back), and the
        range_id is free to retry. A failed startup happens **after**
        a successful recreation: start's rollback leaves the recreated
        range stopped and intact — run ``start()`` once the cause is
        fixed.

        An extension of the implementation class, not part of the
        ``RangeLifecycle`` protocol.
        """
        return self._run_logged(
            "reset", range_id, lambda: self._reset(range_id, start=start), start=start
        )

    def _reset(self, range_id: str, start: bool = False) -> dict:
        """Implementation of reset(); logging is handled by the public method."""
        project = self._project_for_existing_range(range_id)
        entry = self._load_registry().get("ranges", {}).get(range_id)
        states = self._list_container_states(project)
        network = f"{project}-network"
        if not entry and not states and not self._network_exists(network):
            raise RangeNotFoundError(f"no range with range_id {range_id!r} exists")

        # Recover the original configuration: from the registry entry,
        # inferring defaults when the entry is missing (drift). The tool
        # container (2.6.2) isn't a target, so it isn't counted as one, and
        # without an entry its image is read from the container itself.
        # The target type (1.8.1) is the default's when the entry has none.
        target_type = entry.get("target_type", DEFAULT_TARGET_TYPE) if entry else DEFAULT_TARGET_TYPE
        profile = entry.get("profile", "baseline") if entry else "baseline"
        replicas = entry.get("replicas") if entry else None
        tool_image = entry.get("tool_image") if entry else self._tool_image_of(project)
        if isinstance(replicas, bool) or not isinstance(replicas, int) or replicas < 1:
            roles = self._list_container_roles(project)
            replicas = sum(1 for role in roles.values() if role == TARGET_ROLE) or 1

        # Pre-flight: validate the recorded settings before tearing
        # anything down, so an invalid configuration cannot destroy the
        # range and then fail to recreate it.
        if tool_image is not None and not _is_image_name(tool_image):
            raise InvalidRangeError(
                f"cannot reset range {range_id!r}: its recorded tool image "
                f"{tool_image!r} is not a Docker image name"
            )
        try:
            target = target_types.get_target_type(target_type)
        except TargetTypeError as exc:
            raise InvalidRangeError(f"cannot reset range {range_id!r}: its recorded {exc}") from exc
        config_dir = target_types.config_dir(target, profile, self._repo_root)
        if config_dir is None:
            raise InvalidRangeError(
                f"cannot reset range {range_id!r}: its recorded profile "
                f"{profile!r} is not a known profile (expected one of: "
                f"{', '.join(sorted(target.profiles))})"
            )
        if not config_dir.is_dir():
            raise InvalidRangeError(
                f"cannot reset range {range_id!r}: config directory for its "
                f"profile {profile!r} not found: {config_dir}"
            )

        # Stop phase (task 1.3.2): stop running containers gracefully
        # BEFORE destruction, so targets shut down cleanly instead of
        # being force-killed by `docker rm -f`.
        running = sorted(name for name, state in states.items() if state == "running")
        stopped_containers: list[str] = []
        if running:
            self._log(
                logging.INFO, range_id, "reset", "stopping", containers=",".join(running)
            )
            stop_result = self._stop(range_id)
            stopped_containers = [c["name"] for c in stop_result["containers"]]

        self._log(
            logging.INFO, range_id, "reset", "tearing_down", project=project, network=network
        )
        destroyed = self._destroy(range_id)
        self._log(
            logging.INFO,
            range_id,
            "reset",
            "torn_down",
            removed_containers=",".join(destroyed["removed_containers"]) or "none",
            removed_network=destroyed["removed_network"],
        )

        self._log(
            logging.INFO,
            range_id,
            "reset",
            "recreating",
            target_type=target_type,
            profile=profile,
            replicas=replicas,
            tool_image=tool_image,
        )
        created = self._create(
            range_id, profile=profile, replicas=replicas, tool_image=tool_image, target_type=target_type
        )

        # Start phase (task 1.3.5): optionally start the recreated
        # containers, leaving the range running instead of created.
        started_containers: list[str] = []
        if start:
            self._log(
                logging.INFO,
                range_id,
                "reset",
                "starting",
                containers=",".join(created["containers"]),
            )
            start_result = self._start(range_id)
            started_containers = [c["name"] for c in start_result["containers"]]

        return {
            "range_id": range_id,
            "status": "running" if start else "created",
            "target_type": target_type,
            "profile": profile,
            "replicas": replicas,
            "tool_image": tool_image,
            "containers": created["containers"],
            "network": created["network"],
            "stopped_containers": stopped_containers,
            "removed_containers": destroyed["removed_containers"],
            "removed_network": destroyed["removed_network"],
            "started_containers": started_containers,
            "message": (
                "Environment reset to its starting state: running targets were "
                "stopped, resources were torn down, and the environment was "
                "recreated with the original configuration and started."
                if start
                else "Environment reset to its starting state: running targets were "
                "stopped, resources were torn down, and the environment was "
                "recreated with the original configuration. Targets are created "
                "but not started."
                if stopped_containers
                else "Environment reset to its starting state: resources were torn "
                "down and recreated with the original configuration. Targets "
                "are created but not started."
            ),
        }

    def status(self, range_id: str) -> dict:
        """Report a range's state and resources (task 1.2.4).

        Merges the range registry (profile, replicas, timestamps) with live
        Docker inspection (container states, network). The overall status is
        ``running`` when every container runs, ``created`` when all are
        created but never started, ``stopped`` when all are stopped or
        created, ``partial`` when states are mixed or resources are missing,
        and ``missing`` when the range's resources are gone (e.g. removed
        outside the lifecycle). ``active`` is true only for ``running``
        ranges. Each container's ``role`` says whether it's a ``target`` or
        the range's ``tool`` container (2.6.2), and ``tool_image`` names the
        tool container's image, or is None for a range without one; the
        tool container counts toward the status like any other.
        ``target_type`` is the range's target type (1.8.1), or ``unknown``
        for a range that isn't in the registry, like ``profile``. Raises
        ``InvalidRangeError`` for a bad range_id and ``RangeNotFoundError``
        when neither a registry entry nor Docker resources exist for the
        range_id.
        """
        project = self._project_for_existing_range(range_id)
        entry = self._load_registry().get("ranges", {}).get(range_id)
        states = dict(self._list_container_states(project))
        roles = self._list_container_roles(project)
        targets = sum(1 for name in states if roles.get(name, TARGET_ROLE) == TARGET_ROLE)
        network = f"{project}-network"
        network_exists = self._network_exists(network)

        if not entry and not states and not network_exists:
            raise RangeNotFoundError(f"no range with range_id {range_id!r} exists")

        state_values = set(states.values())
        if state_values == {"running"}:
            status = "running"
        elif not state_values:
            status = "missing" if not network_exists else "partial"
        elif state_values == {"created"}:
            status = "created"
        elif state_values <= _STOPPED_STATES:
            status = "stopped"
        else:
            status = "partial"

        if entry:
            tool_image = entry.get("tool_image")
        else:  # not in the registry: the tool container's own image, if it has one
            tool_image = self._tool_image_of(project) if TOOL_ROLE in roles.values() else None

        report = {
            "range_id": range_id,
            "status": status,
            "active": status == "running",
            "target_type": self._recorded_target_type(entry),
            "profile": entry.get("profile", "unknown") if entry else "unknown",
            "replicas": entry.get("replicas", targets) if entry else targets,
            "tool_image": tool_image,
            "created_at": entry.get("created_at") if entry else None,
            "last_started_at": entry.get("last_started_at") if entry else None,
            "last_stopped_at": entry.get("last_stopped_at") if entry else None,
            "containers": [
                {"name": name, "status": _report_state(state), "role": roles.get(name, TARGET_ROLE)}
                for name, state in sorted(states.items())
            ],
            "network": {"name": network, "exists": network_exists},
            "message": f"Environment is {status}{' (active)' if status == 'running' else ''}.",
        }
        return report

    def list(self) -> dict:
        """List every known range and which are active (task 1.2.4).

        Combines registry entries with ranges discovered from Docker
        (containers whose Compose project starts with ``ocmer-``), so ranges
        created outside the registry are still reported. ``active_ranges``
        names the ranges whose containers are all running. Raises
        ``RangeOperationError`` when Docker can't be queried, rather than
        leaving a range out.
        """
        registry = self._load_registry().get("ranges", {})
        range_ids = set(registry) | {
            project.removeprefix(f"{PROJECT_PREFIX}-") for project in self._discover_projects()
        }

        ranges = []
        active_ranges = []
        for range_id in sorted(range_ids):
            try:
                report = self.status(range_id)
            except (InvalidRangeError, RangeNotFoundError):
                continue
            ranges.append(
                {
                    "range_id": report["range_id"],
                    "status": report["status"],
                    "active": report["active"],
                    "containers": len(report["containers"]),
                    "target_type": report["target_type"],
                    "profile": report["profile"],
                }
            )
            if report["active"]:
                active_ranges.append(report["range_id"])

        return {
            "ranges": ranges,
            "active_ranges": active_ranges,
            "message": f"{len(active_ranges)} of {len(ranges)} range(s) active.",
        }

    def verify_teardown(self, range_id: str) -> dict:
        """Check for resources left behind after a teardown (tasks 1.4.3, 1.4.4).

        Searches Docker for what the task-1.4.1 inventory says a range
        owns: containers still carrying the range's Compose
        project label (``com.docker.compose.project=ocmer-<range_id>``)
        and the range's network, compared by its exact name
        (``ocmer-<range_id>-network``). Residue is found whatever state
        it is in and however it was left behind (a partially failed
        ``destroy``, drift, a manually started stray). **This is a
        check, not a cleanup**: it reports what it finds and never
        removes anything.

        Returns a report with ``status`` ``clean`` (nothing found — a
        completed teardown left no containers or networks behind) or
        ``leftovers_found``, with ``leftover_containers`` naming each
        leftover container and its state, and ``leftover_network``
        naming the network when it still exists (``None`` otherwise).
        Finding leftovers is a *successful check*, not an error: the
        method only raises ``InvalidRangeError`` for a malformed
        ``range_id`` or ``RangeOperationError`` when Docker itself
        cannot be queried. Use the returned report (or the script's
        exit code) to decide what to do about residue — usually
        ``destroy()`` again or removing the named resources by hand.

        An extension of the implementation class, not part of the
        ``RangeLifecycle`` protocol.
        """
        return self._run_logged("verify_teardown", range_id, lambda: self._verify_teardown(range_id))

    def _verify_teardown(self, range_id: str) -> dict:
        """Implementation of verify_teardown(); logging is handled by the public method."""
        project = self._project_for_existing_range(range_id)
        states = self._list_container_states(project)
        leftovers = [
            {"name": name, "status": _report_state(state)}
            for name, state in sorted(states.items())
        ]
        # Network check (task 1.4.4): the exact per-range name from the
        # 1.4.1 inventory — never a name pattern, which would match
        # other ranges and the manual ocmer-range network.
        network = f"{project}-network"
        leftover_network = network if self._network_exists(network) else None

        found = leftovers or leftover_network
        parts = []
        if leftovers:
            parts.append(f"{len(leftovers)} leftover container(s) ({', '.join(item['name'] for item in leftovers)})")
        if leftover_network:
            parts.append(f"leftover network {leftover_network}")
        if parts:
            message = f"Teardown check found {' and '.join(parts)} for this environment."
        else:
            message = "Teardown check found no leftover containers or networks for this environment."
        return {
            "range_id": range_id,
            "status": "leftovers_found" if found else "clean",
            "leftover_containers": leftovers,
            "leftover_network": leftover_network,
            "message": message,
        }

    def kill(self, range_id: str) -> dict:
        """Kill an environment as fast as possible, best-effort (story 1.5).

        The kill switch's environment half. Unlike ``destroy`` — the
        graceful shutdown, which verifies removal and fails when
        anything remains — ``kill`` is the instant delete button:
        running containers are force-removed with no stop step, every
        Docker call is tried once at the quick time limit, and a call
        that fails or times out is skipped, not retried and never
        fatal. Resources left behind are acceptable: they are reported
        in ``leftovers`` (the teardown check's 1.4.3/1.4.4 residue
        report) instead of failing the kill. An environment that
        doesn't exist — a pending run whose environment was never
        created, or one already killed — has nothing to remove and is
        killed successfully; ``RangeNotFoundError`` is never raised.

        Returns ``status`` ``killed`` with ``removed_containers`` /
        ``removed_network`` naming what was removed and ``leftovers``
        reporting what (if anything) remains. ``removal_timed_out`` is
        true when a removal ran out of time, so trying it again would
        likely only wait as long once more. Only a malformed
        ``range_id`` (``InvalidRangeError``) or a Docker that can't say
        what is left (``RangeOperationError``) raise — an unanswerable
        leftover check is an error, never a silent ``clean``.

        An extension of the implementation class, not part of the
        ``RangeLifecycle`` protocol.
        """
        self._log(logging.INFO, range_id, "kill", "begin")
        try:
            result = self._kill(range_id)
        except RangeError as exc:
            self._log(logging.ERROR, range_id, "kill", "failed", error=str(exc).splitlines()[0])
            raise
        leftovers = result["leftovers"]
        count = len(leftovers["leftover_containers"]) + (1 if leftovers["leftover_network"] else 0)
        self._log(logging.INFO, range_id, "kill", "success", status=result["status"], leftovers=count)
        return result

    def _kill(self, range_id: str) -> dict:
        """Implementation of kill(); logging is handled by the public method."""
        project = self._project_for_existing_range(range_id)
        network = f"{project}-network"

        # Discovery and removal are best-effort: one try per call at the quick
        # time limit, and a failure is skipped, not retried. When Docker can't
        # even be asked what exists, nothing is removed — the leftover check
        # then asks strictly and raises, so the kill is reported as failed
        # rather than silently doing nothing.
        listing = self._run(
            ["docker", "ps", "-a", "--filter", f"label=com.docker.compose.project={project}",
             "--format", "{{.Names}}"],
            check=False,
        )
        removed_containers: list[str] = []
        removed_network: str | None = None
        removal_timed_out = False
        if listing.returncode != 0:
            # An unanswerable leftover check is an error, never a "clean" report.
            leftover_containers = self._list_containers(project)
        else:
            containers = listing.stdout.split()
            network_exists = self._tolerant_network_exists(network)
            if containers:
                removal = self._run(["docker", "rm", "-f", *containers], check=False)
                removal_timed_out |= removal.returncode == TIMED_OUT
                if removal.returncode == 0:
                    removed_containers = sorted(containers)
            if network_exists:
                removal = self._run(["docker", "network", "rm", network], check=False)
                removal_timed_out |= removal.returncode == TIMED_OUT
                if removal.returncode == 0:
                    removed_network = network
            # Leftover check (tasks 1.4.3/1.4.4): report what remains instead
            # of failing the kill. The tolerant listing can't distinguish
            # "nothing left" from "couldn't be asked", so an empty answer is
            # confirmed strictly.
            leftover_containers = self._tolerant_list_containers(project)
            if not leftover_containers:
                leftover_containers = self._list_containers(project)
        leftover_network = network if self._network_exists(network) else None

        leftovers = {
            "status": "leftovers_found" if leftover_containers or leftover_network else "clean",
            "leftover_containers": sorted(leftover_containers),
            "leftover_network": leftover_network,
        }
        # With leftovers the registry entry is kept, so status() still reports
        # the range and its residue can be cleaned up with destroy.
        if leftovers["status"] == "clean":
            self._remove_range_record(range_id)

        left = len(leftover_containers) + (1 if leftover_network else 0)
        if left:
            message = f"Run environment killed. {left} resource(s) left behind, see leftovers."
        else:
            message = "Run environment killed. No resources left behind."
        return {
            "range_id": range_id,
            "status": "killed",
            "removed_containers": removed_containers,
            "removed_network": removed_network,
            "removal_timed_out": removal_timed_out,
            "leftovers": leftovers,
            "message": message,
        }

    def check_network_health(self, range_id: str) -> dict:
        """Check that a range's containers can communicate with each other.

        Pings every pair of the range's running targets over its
        internal network (the target image installs ``iputils-ping``, so
        ICMP is a valid connectivity test for these targets), and the
        tool container, when the range has one, from each target (2.6.2).
        The tool's image may not have ping, so the tool is only pinged.
        Skipped when fewer than two containers are running — with a single
        container there is no container-to-container path to verify.
        Like ``verify_teardown`` this is a check, not a repair: it
        reports what it finds.

        Returns a report with ``status`` ``passed`` (every pair
        communicated), ``failed`` (with ``failed_pairs`` naming each
        pair that could not), or ``skipped``. Finding a failure is a
        *successful check*, not an error: only a malformed ``range_id``
        (``InvalidRangeError``) or an unreachable Docker daemon
        (``RangeOperationError``) raise.

        An extension of the implementation class, not part of the
        ``RangeLifecycle`` protocol.
        """
        return self._run_logged(
            "network_health",
            range_id,
            lambda: self._check_network_health(range_id),
        )

    def _check_network_health(self, range_id: str) -> dict:
        """Implementation of check_network_health(); logging is handled by the public method."""
        project = self._project_for_existing_range(range_id)
        states = self._list_container_states(project)
        running = sorted(name for name, state in states.items() if state == "running")
        if len(running) < 2:
            return {
                "range_id": range_id,
                "status": "skipped",
                "pairs_tested": 0,
                "failed_pairs": [],
                "message": (
                    "Network health check skipped: fewer than two running "
                    f"containers ({len(running)}), so there is no "
                    "container-to-container path to test."
                ),
            }
        # Only targets that can ping are asked to (1.8.1). A range not in the registry is pinged from as
        # before, since every range was a Linux target that could.
        entry = self._load_registry().get("ranges", {}).get(range_id)
        target = target_types.TARGET_TYPES.get(self._recorded_target_type(entry))
        if target is not None and target_types.PING not in target.capabilities:
            return {
                "range_id": range_id,
                "status": "skipped",
                "pairs_tested": 0,
                "failed_pairs": [],
                "message": (
                    f"Network health check skipped: target type {target.key!r} can't "
                    f"{target_types.CAPABILITIES[target_types.PING]}."
                ),
            }
        # Every unordered pair of targets: with the small replica counts ranges
        # use, this stays a short check while covering each target pair once.
        # Then the tool container from each target, since only the targets'
        # image is known to have ping.
        roles = self._list_container_roles(project)
        targets = [name for name in running if roles.get(name, TARGET_ROLE) == TARGET_ROLE]
        others = [name for name in running if name not in targets]
        pairs = [(targets[i], targets[j]) for i in range(len(targets)) for j in range(i + 1, len(targets))]
        pairs += [(target, other) for target in targets for other in others]
        failed_pairs = []
        for source, destination in pairs:
            result = self._run(
                ["docker", "exec", source, "ping", "-c", "1", "-W", "2", destination],
                check=False,
            )
            if result.returncode != 0:
                failed_pairs.append({"source": source, "destination": destination})
        if failed_pairs:
            listing = "; ".join(
                f"{pair['source']} -> {pair['destination']}" for pair in failed_pairs
            )
            return {
                "range_id": range_id,
                "status": "failed",
                "pairs_tested": len(pairs),
                "failed_pairs": failed_pairs,
                "message": (
                    f"Network health check failed: {len(failed_pairs)} of "
                    f"{len(pairs)} container pair(s) could not communicate: {listing}."
                ),
            }
        return {
            "range_id": range_id,
            "status": "passed",
            "pairs_tested": len(pairs),
            "failed_pairs": [],
            "message": (
                f"Network health check passed: all {len(pairs)} container pair(s) "
                "can communicate over the range network."
            ),
        }

    # ------------------------------------------------------------------
    # Range registry (data/ranges.json)
    # ------------------------------------------------------------------

    def _load_registry(self) -> dict:
        """Read the range registry, returning an empty structure if absent."""
        if not self._registry_path.is_file():
            return {"ranges": {}}
        try:
            registry = json.loads(self._registry_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"ranges": {}}
        if not isinstance(registry, dict) or not isinstance(registry.get("ranges"), dict):
            return {"ranges": {}}
        return registry

    def _save_registry(self, registry: dict) -> None:
        """Write the range registry, creating the data directory if needed.

        The registry is written to a temporary file that then replaces it,
        so a reader always finds a whole file. A half-written one reads as
        empty, and a range created at that moment would then write back only
        its own entry, dropping every other range's.
        """
        self._registry_path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            "w",
            encoding="utf-8",
            dir=self._registry_path.parent,
            prefix=f".{self._registry_path.name}.",
            suffix=".tmp",
            delete=False,
        ) as temporary:
            temporary.write(json.dumps(registry, indent=2) + "\n")
        try:
            for attempt in range(_REGISTRY_REPLACE_ATTEMPTS):
                try:
                    os.replace(temporary.name, self._registry_path)
                    break
                except PermissionError:
                    # Windows refuses while another process has the registry open.
                    if attempt == _REGISTRY_REPLACE_ATTEMPTS - 1:
                        raise
                    time.sleep(_REGISTRY_REPLACE_RETRY_SECONDS)
        finally:
            with suppress(FileNotFoundError):
                os.remove(temporary.name)

    def _record_range(self, range_id: str, **entry: object) -> None:
        """Add or replace a range's registry entry (used by create)."""
        registry = self._load_registry()
        registry.setdefault("ranges", {})[range_id] = {
            "range_id": range_id,
            "created_at": _utcnow(),
            **entry,
        }
        self._save_registry(registry)

    def _stamp_range(self, range_id: str, key: str) -> None:
        """Set a timestamp field on a range's registry entry (start/stop)."""
        registry = self._load_registry()
        entry = registry.get("ranges", {}).get(range_id)
        if entry is not None:
            entry[key] = _utcnow()
            self._save_registry(registry)

    def _remove_range_record(self, range_id: str) -> None:
        """Delete a range's registry entry (used by destroy)."""
        registry = self._load_registry()
        if registry.get("ranges", {}).pop(range_id, None) is not None:
            self._save_registry(registry)

    def _discover_projects(self) -> set[str]:
        """Compose projects of range containers known to Docker."""
        result = self._run(
            [
                "docker",
                "ps",
                "-a",
                "--format",
                "{{.Label \"com.docker.compose.project\"}}",
            ]
        )
        projects = {p for p in result.stdout.split() if p}
        return {p for p in projects if p.startswith(f"{PROJECT_PREFIX}-")}

    def _validate_new_range(
        self,
        range_id: str,
        profile: str,
        replicas: int,
        tool_image: str | None = None,
        target: TargetType | None = None,
    ) -> str:
        """Validate the request and return the Compose project name.

        target is the range's target type (1.8.1), linux-basic when not given. Several replicas
        and a tool container are refused for a type that can't have them.
        """
        target = target or self._target_type(DEFAULT_TARGET_TYPE)
        if not isinstance(range_id, str) or not _RANGE_ID_PATTERN.fullmatch(range_id):
            raise InvalidRangeError(
                "range_id must start with a lowercase letter or digit and contain "
                f"only lowercase letters, digits, '-' and '_' (got {range_id!r})"
            )
        if isinstance(replicas, bool) or not isinstance(replicas, int) or replicas < 1:
            raise InvalidRangeError(f"replicas must be an integer of at least 1 (got {replicas!r})")
        if tool_image is not None and not _is_image_name(tool_image):
            raise InvalidRangeError(
                f"tool_image must be a Docker image name such as alpine:3.20 (got {tool_image!r})"
            )
        try:
            if replicas > 1:
                target_types.require(target, target_types.REPLICAS)
            if tool_image is not None:
                target_types.require(target, target_types.TOOL)
        except TargetTypeError as exc:
            raise InvalidRangeError(str(exc)) from exc

        config_dir = target_types.config_dir(target, profile, self._repo_root)
        if config_dir is None:
            known = ", ".join(sorted(target.profiles))
            raise InvalidRangeError(f"unknown profile {profile!r}; expected one of: {known}")
        if not config_dir.is_dir():
            raise InvalidRangeError(
                f"config directory for profile {profile!r} not found: {config_dir}"
            )

        project = f"{PROJECT_PREFIX}-{range_id}"
        if self._list_containers(project):
            raise DuplicateRangeError(f"a range with range_id {range_id!r} already exists")
        return project

    @staticmethod
    def _target_type(key: object) -> TargetType:
        """The target type with this key (1.8.1). Raises InvalidRangeError for an unknown one."""
        try:
            return target_types.get_target_type(key)
        except TargetTypeError as exc:
            raise InvalidRangeError(str(exc)) from exc

    @staticmethod
    def _recorded_target_type(entry: dict | None) -> str:
        """A range's target type from its registry entry: the default's when the entry has none, as every
        range before 1.8.1 had, and ``unknown`` for a range that isn't in the registry."""
        if not entry:
            return "unknown"
        return entry.get("target_type", DEFAULT_TARGET_TYPE)

    def _compose_env(
        self,
        project: str,
        profile: str,
        network: str,
        tool_image: str | None = None,
        target: TargetType | None = None,
    ) -> dict[str, str]:
        """Environment overrides for compose, keyed to this one range.

        The targets get the target type's image (1.8.1), and TARGET_TYPE and TARGET_PROFILE say
        what they are. The tool service's profile is on only for a range with a tool image,
        whatever this process's own COMPOSE_PROFILES says, so no other range gets a tool container.
        """
        target = target or self._target_type(DEFAULT_TARGET_TYPE)
        env = os.environ.copy()
        env.update(
            {
                "COMPOSE_PROJECT_NAME": project,
                "TARGET_IMAGE": target.image,
                "TARGET_NETWORK": network,
                "TARGET_TYPE": target.key,
                "TARGET_PROFILE": profile,
                # compose.yaml still reads this, although compose.lifecycle.yaml removes the
                # mount that uses it; the config is copied in by _copy_profile_config instead.
                "TARGET_CONFIG_DIR": f"./{target.config_root}/{target.profiles[profile]}",
                "COMPOSE_PROFILES": TOOL_SERVICE if tool_image is not None else "",
            }
        )
        if tool_image is not None:
            env["TOOL_IMAGE"] = tool_image
        else:
            env.pop("TOOL_IMAGE", None)
        return env

    def _copy_profile_config(self, target: TargetType, profile: str, containers: list[str]) -> None:
        """Copy the target type's config files for the profile into each target's /etc/ocmer/config.

        Runs after ``up --no-start`` and before the targets start, so a target type whose image
        applies its config when it starts (linux-ssh's SSH server) finds it there. ``docker cp``
        reads the files where this code runs and sends them to Docker, so it works from the host
        and from inside the backend container alike, unlike a file mount.
        """
        config_dir = target_types.config_dir(target, profile, self._repo_root)
        if config_dir is None:  # _validate_new_range has refused it already
            raise RangeOperationError(f"target type {target.key!r} has no profile {profile!r}")
        try:
            with tempfile.TemporaryDirectory() as staging:
                # docker cp needs the destination's parent folder to exist, and the target
                # image has no /etc/ocmer, so stage the files as ocmer/config/ and copy that
                # whole folder into /etc.
                shutil.copytree(config_dir, Path(staging) / "ocmer" / "config")
                for container in containers:
                    self._run(
                        ["docker", "cp", str(Path(staging) / "ocmer"), f"{container}:/etc/"],
                        timeout=DOCKER_SLOW_TIMEOUT_SECONDS,
                    )
        except OSError as exc:
            raise RangeOperationError(f"could not stage the config in {config_dir}: {exc}") from exc

    def _project_for_existing_range(self, range_id: str) -> str:
        """Validate range_id and return the Compose project name for it."""
        if not isinstance(range_id, str) or not _RANGE_ID_PATTERN.fullmatch(range_id):
            raise InvalidRangeError(
                "range_id must start with a lowercase letter or digit and contain "
                f"only lowercase letters, digits, '-' and '_' (got {range_id!r})"
            )
        return f"{PROJECT_PREFIX}-{range_id}"

    def _list_container_states(self, project: str) -> dict[str, str]:
        """Map container name -> Docker state (created, running, exited...) for a project."""
        result = self._run(
            [
                "docker",
                "ps",
                "-a",
                "--filter",
                f"label=com.docker.compose.project={project}",
                "--format",
                "{{.Names}}\t{{.State}}",
            ]
        )
        states: dict[str, str] = {}
        for line in result.stdout.splitlines():
            name, _, state = line.partition("\t")
            if name:
                states[name] = state
        return states

    def _list_container_roles(self, project: str) -> dict[str, str]:
        """Map container name -> role for a project: ``tool`` for its tool container, ``target`` for the rest.

        The role comes from the Compose service label each container gets, so it doesn't depend on
        the container's name.
        """
        result = self._run(
            [
                "docker",
                "ps",
                "-a",
                "--filter",
                f"label=com.docker.compose.project={project}",
                "--format",
                '{{.Names}}\t{{.Label "com.docker.compose.service"}}',
            ]
        )
        roles: dict[str, str] = {}
        for line in result.stdout.splitlines():
            name, _, service = line.partition("\t")
            if name:
                roles[name] = TOOL_ROLE if service == TOOL_SERVICE else TARGET_ROLE
        return roles

    def _tool_image_of(self, project: str) -> str | None:
        """The image a project's tool container was created from, or None when it has no tool container."""
        result = self._run(
            [
                "docker",
                "ps",
                "-a",
                "--filter",
                f"label=com.docker.compose.project={project}",
                "--filter",
                f"label=com.docker.compose.service={TOOL_SERVICE}",
                "--format",
                "{{.Image}}",
            ]
        )
        images = result.stdout.split()
        return images[0] if images else None

    def _image_exists(self, image: str) -> bool:
        result = self._run(["docker", "image", "inspect", image], check=False)
        return result.returncode == 0

    def _network_exists(self, network: str) -> bool:
        """Whether this exact network exists. Raises ``RangeOperationError`` if Docker can't say.

        ``docker network inspect`` fails the same way for a missing network and an
        unreachable Docker, so it can't tell them apart. The name filter also matches
        partial names, so the result is compared exactly.
        """
        result = self._run(["docker", "network", "ls", "--filter", f"name={network}", "--format", "{{.Name}}"])
        return network in result.stdout.split()

    def _tolerant_network_exists(self, network: str) -> bool:
        """Whether a network exists, without raising on Docker errors.

        When Docker can't say, the network counts as still there, so a rollback
        never reports it as gone without knowing.
        """
        try:
            return self._network_exists(network)
        except RangeOperationError:
            return True

    def _tolerant_list_containers(self, project: str) -> list[str]:
        """List a project's containers without raising on Docker errors."""
        result = self._run(
            [
                "docker",
                "ps",
                "-a",
                "--filter",
                f"label=com.docker.compose.project={project}",
                "--format",
                "{{.Names}}",
            ],
            check=False,
        )
        return result.stdout.split() if result.returncode == 0 else []

    def _rollback_failed_create(self, project: str, network: str) -> list[str]:
        """Remove partially created resources after a failed creation.

        Returns the names of resources that could not be removed, so the
        error raised to the caller can report them (task 1.2.6). All Docker
        calls are best-effort: rollback must never mask the original
        failure. Removals are retried briefly because compose can hold
        failed resources in a transient state right after an error.
        """
        for attempt in range(_ROLLBACK_ATTEMPTS):
            containers = self._tolerant_list_containers(project)
            if containers:
                self._run(["docker", "rm", "-f", *containers], check=False)
            if self._tolerant_network_exists(network):
                self._run(["docker", "network", "rm", network], check=False)
            if not self._tolerant_list_containers(project) and not self._tolerant_network_exists(network):
                return []
            if attempt < _ROLLBACK_ATTEMPTS - 1:
                time.sleep(_ROLLBACK_RETRY_SECONDS)

        leftovers: list[str] = []
        if self._tolerant_list_containers(project):
            leftovers.append(f"containers of project {project!r}")
        if self._tolerant_network_exists(network):
            leftovers.append(f"network {network!r}")
        return leftovers

    def _tolerant_list_states(self, project: str) -> dict[str, str]:
        """Map container name -> state without raising on Docker errors."""
        result = self._run(
            [
                "docker",
                "ps",
                "-a",
                "--filter",
                f"label=com.docker.compose.project={project}",
                "--format",
                "{{.Names}}\t{{.State}}",
            ],
            check=False,
        )
        if result.returncode != 0:
            return {}
        states: dict[str, str] = {}
        for line in result.stdout.splitlines():
            name, _, state = line.partition("\t")
            if name:
                states[name] = state
        return states

    def _rollback_failed_start(self, project: str) -> dict[str, str]:
        """Return a partially started range to a fully stopped state.

        Stops every container that did start, so a failed ``start`` leaves
        the range in the defined stopped state it was in before (task
        1.2.6). Returns the container states after the rollback.
        """
        states = self._tolerant_list_states(project)
        running = sorted(name for name, state in states.items() if state == "running")
        if running:
            self._run(["docker", "stop", *running], check=False, timeout=DOCKER_SLOW_TIMEOUT_SECONDS)
            states = self._tolerant_list_states(project)
        return states

    def _list_containers(self, project: str) -> list[str]:
        result = self._run(
            [
                "docker",
                "ps",
                "-a",
                "--filter",
                f"label=com.docker.compose.project={project}",
                "--format",
                "{{.Names}}",
            ]
        )
        return sorted(result.stdout.split())

    def _compose(
        self,
        project: str,
        env: dict[str, str],
        *args: str,
        timeout: float = DOCKER_SLOW_TIMEOUT_SECONDS,
    ) -> subprocess.CompletedProcess:
        cmd = [
            "docker",
            "compose",
            "--project-directory",
            str(self._repo_root),
            "-f",
            str(self._compose_file),
            # Removes compose.yaml's config mount; see LIFECYCLE_COMPOSE_OVERRIDE.
            "-f",
            str(self._compose_override),
            "-p",
            project,
            *args,
        ]
        return self._run(cmd, env=env, timeout=timeout)

    def _run(
        self,
        cmd: list[str],
        env: dict[str, str] | None = None,
        check: bool = True,
        timeout: float = DOCKER_TIMEOUT_SECONDS,
    ) -> subprocess.CompletedProcess:
        try:
            result = subprocess.run(cmd, capture_output=True, text=True, env=env, check=False, timeout=timeout)
        except OSError as exc:
            raise RangeOperationError(f"failed to run {cmd[0]!r}: {exc}") from exc
        except subprocess.TimeoutExpired as exc:
            message = f"command timed out after {timeout} seconds: {' '.join(cmd)}"
            if check:
                raise RangeOperationError(message) from exc
            # Best-effort callers only look at the return code, so they carry on as after any failure.
            return subprocess.CompletedProcess(cmd, TIMED_OUT, stdout="", stderr=message)
        if check and result.returncode != 0:
            detail = (result.stderr or result.stdout or "").strip()
            raise RangeOperationError(f"command failed: {' '.join(cmd)}\n{detail}")
        return result
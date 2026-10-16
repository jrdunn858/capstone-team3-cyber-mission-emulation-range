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
  created but not started, matching the contract. The image is built from
  the Linux target template (docker/linux) only when it is missing.

``start``, ``stop`` and ``destroy`` are implemented (``start``/``stop`` act
on the range's existing containers with ``docker start`` / ``docker stop``;
``destroy`` force-removes the containers and the range's network with
``docker rm`` / ``docker network rm``). The full lifecycle is available.
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from typing import Protocol

from ocmer.config import settings

COMPOSE_SERVICE = "linux-target"
"""Service name of the Linux target in compose.yaml."""

PROJECT_PREFIX = "ocmer"
"""Compose project names are ``<PROJECT_PREFIX>-<range_id>``."""

PROFILE_CONFIG_DIRS = {
    # profile -> config directory, relative to the repository root
    "baseline": "default",
    "default": "default",
    "lab": "lab",
}

_RANGE_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]*$")

_STOPPED_STATES = frozenset({"exited", "created"})
"""Docker container states that count as stopped for lifecycle purposes.

``created`` is included because a created-but-never-started container is
already stopped from the range's point of view.
"""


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
    ) -> dict:
        """Create an environment without starting its targets."""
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

    def create(
        self,
        range_id: str,
        profile: str = "baseline",
        replicas: int = 1,
    ) -> dict:
        """Create an environment without starting its targets.

        Builds the target image from the Linux target template if it is
        missing, then creates ``replicas`` target containers on a dedicated
        internal network. Raises ``InvalidRangeError`` for a bad range_id,
        unknown profile or replica count below 1, ``DuplicateRangeError``
        if the range already exists, and ``RangeOperationError`` when a
        Docker operation fails.
        """
        project = self._validate_new_range(range_id, profile, replicas)
        network = f"{project}-network"
        env = self._compose_env(project, profile, network)

        if not self._image_exists(settings.target_image):
            self._compose(project, env, "build")

        self._compose(
            project,
            env,
            "up",
            "--no-start",
            "--scale",
            f"{COMPOSE_SERVICE}={replicas}",
        )

        containers = self._list_containers(project)
        return {
            "range_id": range_id,
            "status": "created",
            "profile": profile,
            "replicas": replicas,
            "containers": containers,
            "network": network,
            "message": "Environment created successfully. Targets are created but not started.",
        }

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
        project = self._project_for_existing_range(range_id)
        containers = self._list_containers(project)
        if not containers:
            raise RangeNotFoundError(f"no range with range_id {range_id!r} exists")

        already_running = all(
            state == "running" for state in self._list_container_states(project).values()
        )
        if not already_running:
            self._run(["docker", "start", *containers])

        statuses = dict(self._list_container_states(project))
        not_running = {name: state for name, state in statuses.items() if state != "running"}
        if not_running:
            raise RangeOperationError(
                f"range {range_id!r} failed to start; container states: {statuses}"
            )

        return {
            "range_id": range_id,
            "status": "running",
            "containers": [{"name": name, "status": "running"} for name in sorted(statuses)],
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
        project = self._project_for_existing_range(range_id)
        states = dict(self._list_container_states(project))
        if not states:
            raise RangeNotFoundError(f"no range with range_id {range_id!r} exists")

        already_stopped = all(state in _STOPPED_STATES for state in states.values())
        running = sorted(name for name, state in states.items() if state == "running")
        if running:
            self._run(["docker", "stop", *running])

        states = dict(self._list_container_states(project))
        not_stopped = {
            name: state for name, state in states.items() if state not in _STOPPED_STATES
        }
        if not_stopped:
            raise RangeOperationError(
                f"range {range_id!r} failed to stop; container states: {states}"
            )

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
        project = self._project_for_existing_range(range_id)
        network = f"{project}-network"
        containers = self._list_containers(project)
        network_exists = self._network_exists(network)
        if not containers and not network_exists:
            raise RangeNotFoundError(f"no range with range_id {range_id!r} exists")

        if containers:
            self._run(["docker", "rm", "-f", *containers])
        if network_exists:
            self._run(["docker", "network", "rm", network])

        remaining = self._list_containers(project)
        if remaining or self._network_exists(network):
            raise RangeOperationError(
                f"range {range_id!r} failed to destroy; "
                f"remaining containers: {remaining or 'none'}, "
                f"network exists: {self._network_exists(network)}"
            )

        return {
            "range_id": range_id,
            "status": "destroyed",
            "removed_containers": containers,
            "removed_network": network,
            "message": "Environment destroyed successfully.",
        }

    def _validate_new_range(self, range_id: str, profile: str, replicas: int) -> str:
        """Validate the request and return the Compose project name."""
        if not isinstance(range_id, str) or not _RANGE_ID_PATTERN.fullmatch(range_id):
            raise InvalidRangeError(
                "range_id must start with a lowercase letter or digit and contain "
                f"only lowercase letters, digits, '-' and '_' (got {range_id!r})"
            )
        if isinstance(replicas, bool) or not isinstance(replicas, int) or replicas < 1:
            raise InvalidRangeError(f"replicas must be an integer of at least 1 (got {replicas!r})")
        if profile not in PROFILE_CONFIG_DIRS:
            known = ", ".join(sorted(PROFILE_CONFIG_DIRS))
            raise InvalidRangeError(f"unknown profile {profile!r}; expected one of: {known}")

        config_dir = self._repo_root / "config" / PROFILE_CONFIG_DIRS[profile]
        if not config_dir.is_dir():
            raise InvalidRangeError(
                f"config directory for profile {profile!r} not found: {config_dir}"
            )

        project = f"{PROJECT_PREFIX}-{range_id}"
        if self._list_containers(project):
            raise DuplicateRangeError(f"a range with range_id {range_id!r} already exists")
        return project

    def _compose_env(self, project: str, profile: str, network: str) -> dict[str, str]:
        """Environment overrides for compose, keyed to this one range."""
        env = os.environ.copy()
        env.update(
            {
                "COMPOSE_PROJECT_NAME": project,
                "TARGET_IMAGE": settings.target_image,
                "TARGET_NETWORK": network,
                "TARGET_PROFILE": profile,
                "TARGET_CONFIG_DIR": f"./config/{PROFILE_CONFIG_DIRS[profile]}",
            }
        )
        return env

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

    def _image_exists(self, image: str) -> bool:
        result = self._run(["docker", "image", "inspect", image], check=False)
        return result.returncode == 0

    def _network_exists(self, network: str) -> bool:
        result = self._run(["docker", "network", "inspect", network], check=False)
        return result.returncode == 0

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

    def _compose(self, project: str, env: dict[str, str], *args: str) -> subprocess.CompletedProcess:
        cmd = [
            "docker",
            "compose",
            "--project-directory",
            str(self._repo_root),
            "-f",
            str(self._compose_file),
            "-p",
            project,
            *args,
        ]
        return self._run(cmd, env=env)

    def _run(
        self,
        cmd: list[str],
        env: dict[str, str] | None = None,
        check: bool = True,
    ) -> subprocess.CompletedProcess:
        try:
            result = subprocess.run(cmd, capture_output=True, text=True, env=env, check=False)
        except OSError as exc:
            raise RangeOperationError(f"failed to run {cmd[0]!r}: {exc}") from exc
        if check and result.returncode != 0:
            detail = (result.stderr or result.stdout or "").strip()
            raise RangeOperationError(f"command failed: {' '.join(cmd)}\n{detail}")
        return result
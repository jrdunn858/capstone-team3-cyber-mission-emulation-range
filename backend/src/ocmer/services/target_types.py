"""Target types: what kind of machine a range's targets are (1.8.1).

A scenario names its target in ``target_template``, and a run builds its range's targets from that
template. Each template is a target type here, which says:

- the image the targets are created from, and the folder under docker/ it's built from when this
  computer doesn't have it (after the image it's built on, if any);
- where each profile's configuration is, the folder the range lifecycle copies into every target's
  /etc/ocmer/config, with the Scenario Janitor's baseline for that profile inside it;
- the Compose service the targets are, in compose.yaml;
- what its targets can do (CAPABILITIES): run a scenario step's command, have a tool container next
  to them, be started more than once in a range, ping other containers, be checked against a baseline.

The range lifecycle (ocmer.services.range_lifecycle) reads a range's type to create it, the step
runner (ocmer.services.step_execution) to run a command in a target, and the Scenario Janitor
(ocmer.services.scenario_janitor) to find a profile's baseline, so none of them is written for one
kind of target. An operation a type can't do is refused with UnsupportedTargetOperation, saying what
and which types can, before anything is created. The scenario check's template catalog
(EPIC1_TEMPLATE_CATALOG in ocmer.services.scenario_validation) is this catalog's keys, and each key has
a row in the target_templates table, which a test keeps the same.

Every type has every profile (baseline and default share one folder, lab has its own), so a scenario's
profile is the same choice whatever its template; what a profile changes is up to the type. Adding a
type: a folder under docker/ with its Dockerfile, a folder under config/ with each profile's files and
its baseline/manifest.json, an entry in TARGET_TYPES, and a migration that adds its target_templates
row. The README's "Target types" section has the list, with linux-ssh as the example.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

from ocmer.config import settings

DEFAULT_TARGET_TYPE = "linux-basic"
"""The target type a range has when none is given, and that every range created before 1.8.1 has."""

# What a target type's targets can do.
EXEC = "exec"
"""Run a scenario step's command, with docker exec, timeout and sh (2.6.3)."""
TOOL = "tool"
"""Have a tool container next to them (2.6.2)."""
REPLICAS = "replicas"
"""Be started more than once in one range."""
PING = "ping"
"""Ping other containers, which the network health check does."""
BASELINE_CHECK = "baseline_check"
"""Be checked against, and cleaned back to, a Scenario Janitor baseline (1.6)."""

CAPABILITIES: Mapping[str, str] = MappingProxyType(
    {
        EXEC: "run a scenario step's command",
        TOOL: "have a tool container next to it",
        REPLICAS: "start more than one target in a range",
        PING: "ping other containers",
        BASELINE_CHECK: "be checked against a Scenario Janitor baseline",
    }
)
"""Each capability, in the words an error uses after "can't"."""

LINUX_PROFILES: Mapping[str, str] = MappingProxyType({"baseline": "default", "default": "default", "lab": "lab"})
"""Profile -> its folder, for a type whose baseline and default profiles share one configuration."""


class TargetTypeError(ValueError):
    """A target type that doesn't exist, or can't do what was asked."""


class UnknownTargetType(TargetTypeError, LookupError):
    """No target type has this key."""


class UnsupportedTargetOperation(TargetTypeError):
    """The target type can't do what was asked, such as start a tool container next to it."""


@dataclass(frozen=True)
class TargetType:
    """One kind of target, keyed by the target_template that scenarios name it with."""

    key: str
    name: str
    description: str
    os_family: str
    """As the target_templates table records it: Linux, Windows or Container."""
    build_context: str
    """The folder, relative to the repository root, whose Dockerfile builds the image."""
    config_root: str
    """The folder, relative to the repository root, holding each profile's folder."""
    profiles: Mapping[str, str]
    """Profile -> its folder under config_root."""
    capabilities: frozenset[str]
    image_name: str | None = None
    """The image's name; None for the image named by OCMER_TARGET_IMAGE (settings.target_image)."""
    base: str | None = None
    """The target type whose image this one's is built on: built first when missing, and passed to the
    build as BASE_IMAGE."""
    service: str = "linux-target"
    """The Compose service in compose.yaml that the targets are. Steps and other targets reach them by this name."""

    @property
    def image(self) -> str:
        """The image the targets are created from."""
        return self.image_name or settings.target_image


_LINUX_CAPABILITIES = frozenset(CAPABILITIES)

TARGET_TYPES: Mapping[str, TargetType] = MappingProxyType(
    {
        "linux-basic": TargetType(
            key="linux-basic",
            name="Linux basic",
            description=(
                "Ubuntu 24.04 container with everyday Linux commands and ping. Nothing listens on any "
                "port. The lab profile gives it the lab configuration file."
            ),
            os_family="Linux",
            build_context="docker/linux",
            config_root="config",
            profiles=LINUX_PROFILES,
            capabilities=_LINUX_CAPABILITIES,
        ),
        "linux-ssh": TargetType(
            key="linux-ssh",
            name="Linux with an SSH server",
            description=(
                "The Linux basic target with an OpenSSH server on port 22, on the run's private network "
                "only. The baseline profile turns password login off, and lab turns it on."
            ),
            os_family="Linux",
            image_name="ocmer-linux-ssh-target:latest",
            build_context="docker/linux-ssh",
            base="linux-basic",
            config_root="config/linux-ssh",
            profiles=LINUX_PROFILES,
            capabilities=_LINUX_CAPABILITIES,
        ),
    }
)
"""Every target type, by key. A scenario's target_template must be one of these keys."""


def get_target_type(key: object) -> TargetType:
    """The target type with this key. Raises UnknownTargetType, naming the known keys, for any other."""
    if isinstance(key, str) and key in TARGET_TYPES:
        return TARGET_TYPES[key]
    raise UnknownTargetType(
        f"unknown target type {key!r}; expected one of: {', '.join(sorted(TARGET_TYPES))}"
    )


def require(target: TargetType, capability: str) -> None:
    """Raise UnsupportedTargetOperation, saying which types can, when the target type can't do this."""
    if capability in target.capabilities:
        return
    able = sorted(key for key, other in TARGET_TYPES.items() if capability in other.capabilities)
    raise UnsupportedTargetOperation(
        f"target type {target.key!r} can't {CAPABILITIES[capability]}"
        + (f"; target types that can: {', '.join(able)}" if able else "")
    )


def config_dir(target: TargetType, profile: str, repo_root: Path) -> Path | None:
    """The folder with a profile's configuration for this target type, or None when the type has no such profile."""
    folder = target.profiles.get(profile)
    return None if folder is None else repo_root / target.config_root / folder


def command_argv(target: TargetType | None, command: str, limit_seconds: int) -> list[str]:
    """How a step's command runs in a container, as what follows docker exec <container> (2.6.3).

    target is the container's target type, or None for a range's tool container. Either way the command
    runs with sh, under timeout -s KILL, so a command that runs too long is stopped inside the container.
    Raises UnsupportedTargetOperation for a target type that can't run a command.
    """
    if target is not None:
        require(target, EXEC)
    return ["timeout", "-s", "KILL", str(limit_seconds), "sh", "-c", command]

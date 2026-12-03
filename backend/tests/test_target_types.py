"""Target types (1.8.1): the catalog, and the lifecycle, step runner, runs and Janitor that read it.

Lifecycle tests use the docker fixture's fake Docker; the runs and catalog-table tests need a running
PostgreSQL (see README), and are skipped if it can't connect. linux-ssh (1.8.5) is the second type.
"""

import dataclasses
import json
import re
from pathlib import Path
from typing import get_args

import pytest

from ocmer.api.schemas.scenarios import Profile, Scenario
from ocmer.api.schemas.scenarios import TestStep as Step  # not "TestStep", or pytest takes it for tests
from ocmer.config import settings
from ocmer.db.run_queries import get_run_detail
from ocmer.db.runs import build_test_plan, provision_environment
from ocmer.db.scenarios import save_scenario
from ocmer.services import range_lifecycle, scenario_janitor, step_execution, target_types
from ocmer.services.attacker_event_recorder import AttackerEventRecorder
from ocmer.services.range_lifecycle import (
    DOCKER_BUILD_TIMEOUT_SECONDS,
    PROFILE_CONFIG_DIRS,
    InvalidRangeError,
    RangeOperationError,
)
from ocmer.services.scenario_janitor import BaselineError, BaselineManifest, load_baseline
from ocmer.services.scenario_validation import EPIC1_TEMPLATE_CATALOG, validate_scenario_file
from ocmer.services.step_execution import run_step as real_run_step  # before no_real_steps replaces it
from ocmer.services.target_types import (
    BASELINE_CHECK,
    DEFAULT_TARGET_TYPE,
    EXEC,
    TARGET_TYPES,
    UnknownTargetType,
    UnsupportedTargetOperation,
    command_argv,
    get_target_type,
    require,
)

REPO = Path(__file__).resolve().parents[2]
RANGE = "range-0001"
PROJECT = f"ocmer-{RANGE}"
SSH_IMAGE = "ocmer-linux-ssh-target:latest"
EXAMPLES = REPO / "data" / "examples" / "valid"


def made_up(*capabilities, **changes):
    """A target type no repository folder is written for: the Linux one's folders under another key and image."""
    linux = get_target_type("linux-basic")
    return dataclasses.replace(
        linux,
        key="made-up",
        name="Made up",
        image_name="ocmer-made-up-target:latest",
        capabilities=frozenset(capabilities) if capabilities else linux.capabilities,
        **changes,
    )


def compose_up_environments(docker):
    """The compose environment each compose up was given, in order."""
    return [env for cmd, env in docker.commands if cmd[1] == "compose" and "up" in cmd]


@pytest.fixture
def copied_from(monkeypatch):
    """The config folders the lifecycle copies into targets, in order."""
    sources = []
    copytree = range_lifecycle.shutil.copytree

    def spy(source, destination, *args, **kwargs):
        # copytree calls itself for each folder inside; only the profile folder's own copy counts.
        if Path(destination).parts[-2:] == ("ocmer", "config"):
            sources.append(Path(source))
        return copytree(source, destination, *args, **kwargs)

    monkeypatch.setattr(range_lifecycle.shutil, "copytree", spy)
    return sources


# ---- The catalog and the folders it names.


def test_every_type_has_its_image_folder_profiles_and_baselines():
    for target in TARGET_TYPES.values():
        assert (REPO / target.build_context / "Dockerfile").is_file(), target.key
        assert target.base is None or target.base in TARGET_TYPES, target.key
        # The scenario format's profiles are the same choice whatever the template (decided Dec 1).
        assert set(target.profiles) == set(get_args(Profile)) == set(PROFILE_CONFIG_DIRS), target.key
        assert re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", target.key)  # target_templates' key rule
        assert target.os_family in ("Linux", "Windows", "Container")  # target_templates' os rule
        for profile in target.profiles:
            folder = target_types.config_dir(target, profile, REPO)
            assert folder.is_dir(), (target.key, profile)
            if BASELINE_CHECK in target.capabilities:
                manifest = folder / "baseline" / "manifest.json"
                BaselineManifest.model_validate(json.loads(manifest.read_text(encoding="utf-8")))


def test_the_scenario_check_accepts_exactly_the_target_types():
    assert EPIC1_TEMPLATE_CATALOG == frozenset(TARGET_TYPES)
    # The shipped types are there; a new type needs only its catalog entry, not an edit here.
    assert {"linux-basic", "linux-ssh"} <= EPIC1_TEMPLATE_CATALOG


def test_the_target_templates_table_has_a_row_for_each_target_type_and_no_other(conn):
    rows = conn.execute(
        "SELECT template_key, name, target_os_family FROM ocmer.target_templates WHERE is_active"
    ).fetchall()

    assert {key: (name, os_family) for key, name, os_family in rows} == {
        key: (target.name, target.os_family) for key, target in TARGET_TYPES.items()
    }


def test_linux_ssh_turns_password_login_off_with_baseline_and_on_with_lab():
    ssh = get_target_type("linux-ssh")
    settings_line = re.compile(r"^PasswordAuthentication (yes|no)\s*$", re.MULTILINE)
    expected = {"baseline": "no", "default": "no", "lab": "yes"}

    for profile, value in expected.items():
        sshd_conf = (target_types.config_dir(ssh, profile, REPO) / "sshd.conf").read_text(encoding="utf-8")
        assert settings_line.findall(sshd_conf) == [value], profile
    # The image has sshd read the profile's file where the lifecycle copies it.
    include = (REPO / "docker" / "linux-ssh" / "00-ocmer.conf").read_text(encoding="utf-8")
    assert "Include /etc/ocmer/config/sshd.conf" in include.splitlines()


def test_the_ssh_example_runs_on_linux_ssh_with_its_steps():
    scenario = validate_scenario_file(EXAMPLES / "ssh-password-auth.json")

    assert scenario.target_template == "linux-ssh"
    assert all(case.steps for case in scenario.test_cases)


def test_an_unknown_type_is_refused_naming_the_known_ones():
    with pytest.raises(UnknownTargetType, match=r"unknown target type 'windows'; expected one of: linux-basic, linux-ssh"):
        get_target_type("windows")
    with pytest.raises(UnknownTargetType):
        get_target_type(None)


def test_an_operation_a_type_cant_do_says_what_and_which_types_can(target_type_catalog):
    target = made_up(EXEC)
    target_type_catalog(target)

    with pytest.raises(UnsupportedTargetOperation) as error:
        require(target, target_types.TOOL)

    assert str(error.value) == (
        "target type 'made-up' can't have a tool container next to it; target types that can: linux-basic, linux-ssh"
    )


def test_a_command_runs_with_sh_under_timeout_in_every_linux_type_and_the_tool_container():
    for key in TARGET_TYPES:
        assert command_argv(get_target_type(key), "id", 5) == ["timeout", "-s", "KILL", "5", "sh", "-c", "id"]
    assert command_argv(None, "id", 5) == ["timeout", "-s", "KILL", "5", "sh", "-c", "id"]


# ---- The lifecycle builds each type's targets (1.8.1).


def test_a_range_is_created_as_its_target_type(docker, lifecycle, copied_from):
    created = lifecycle.create(RANGE, profile="lab", target_type="linux-ssh")

    [env] = compose_up_environments(docker)
    assert env["TARGET_IMAGE"] == SSH_IMAGE
    assert env["TARGET_TYPE"] == "linux-ssh"
    assert env["TARGET_PROFILE"] == "lab"
    assert copied_from == [REPO / "config" / "linux-ssh" / "lab"]
    assert created["target_type"] == "linux-ssh"
    assert lifecycle.status(RANGE)["target_type"] == "linux-ssh"
    assert lifecycle.start(RANGE)["target_type"] == "linux-ssh"
    assert lifecycle.list()["ranges"][0]["target_type"] == "linux-ssh"


def test_the_default_type_is_linux_basic_and_its_registry_entry_is_as_before(docker, lifecycle, copied_from):
    created = lifecycle.create(RANGE, profile="lab")

    [env] = compose_up_environments(docker)
    assert env["TARGET_IMAGE"] == settings.target_image
    assert copied_from == [REPO / "config" / "lab"]
    assert created["target_type"] == lifecycle.status(RANGE)["target_type"] == DEFAULT_TARGET_TYPE
    entry = json.loads((settings.data_dir / "ranges.json").read_text(encoding="utf-8"))["ranges"][RANGE]
    assert "target_type" not in entry


def test_a_reset_recreates_the_range_as_its_target_type(docker, lifecycle, copied_from):
    lifecycle.create(RANGE, profile="lab", target_type="linux-ssh")

    reset = lifecycle.reset(RANGE)

    assert [env["TARGET_IMAGE"] for env in compose_up_environments(docker)] == [SSH_IMAGE, SSH_IMAGE]
    assert copied_from == [REPO / "config" / "linux-ssh" / "lab"] * 2
    assert reset["target_type"] == "linux-ssh"


def test_an_unknown_type_is_refused_before_docker_is_asked(docker, lifecycle):
    with pytest.raises(InvalidRangeError, match="unknown target type 'cisco-ios'"):
        lifecycle.create(RANGE, target_type="cisco-ios")

    assert docker.calls == []


def test_a_missing_image_is_built_from_its_folder_after_the_one_it_is_built_on(docker, lifecycle):
    docker.image = False  # the Linux target's image
    docker.missing_images.add(SSH_IMAGE)

    lifecycle.create(RANGE, target_type="linux-ssh")

    builds = [cmd for cmd, _ in docker.commands if cmd[1] == "build"]
    assert builds == [
        ["docker", "build", "-t", settings.target_image, str(REPO / "docker" / "linux")],
        [
            "docker", "build", "--build-arg", f"BASE_IMAGE={settings.target_image}",
            "-t", SSH_IMAGE, str(REPO / "docker" / "linux-ssh"),
        ],
    ]
    assert docker.limits("build") == {DOCKER_BUILD_TIMEOUT_SECONDS}
    assert docker.built == [settings.target_image, SSH_IMAGE]


def test_an_image_on_this_computer_is_not_built(docker, lifecycle):
    lifecycle.create(RANGE, target_type="linux-ssh")

    assert docker.built == []


def test_an_image_that_cant_be_built_stops_creation_before_anything_exists(docker, lifecycle):
    docker.missing_images.add(SSH_IMAGE)
    docker.fail.add("build")

    with pytest.raises(RangeOperationError, match=r"couldn't be built from docker/linux-ssh"):
        lifecycle.create(RANGE, target_type="linux-ssh")

    assert "compose up" not in [name for name, _ in docker.calls]
    assert docker.containers == {}


def test_what_a_type_cant_have_is_refused_before_docker_is_asked(docker, lifecycle, target_type_catalog):
    target_type_catalog(made_up(EXEC))

    with pytest.raises(InvalidRangeError, match="'made-up' can't have a tool container next to it"):
        lifecycle.create(RANGE, tool_image="alpine:3.20", target_type="made-up")
    with pytest.raises(InvalidRangeError, match="'made-up' can't start more than one target in a range"):
        lifecycle.create(RANGE, replicas=2, target_type="made-up")

    assert docker.calls == []


def test_a_new_type_needs_only_its_catalog_entry(docker, lifecycle, target_type_catalog, copied_from):
    # No lifecycle code knows "made-up": its image, folders and capabilities come from the catalog.
    target_type_catalog(made_up())
    docker.missing_images.add("ocmer-made-up-target:latest")

    lifecycle.create(RANGE, profile="lab", tool_image="alpine:3.20", target_type="made-up")

    [env] = compose_up_environments(docker)
    assert env["TARGET_IMAGE"] == "ocmer-made-up-target:latest"
    assert docker.built == ["ocmer-made-up-target:latest"]
    assert copied_from == [REPO / "config" / "lab"]
    assert lifecycle.status(RANGE)["target_type"] == "made-up"


def test_the_network_check_skips_a_type_that_cant_ping(docker, lifecycle, target_type_catalog):
    target_type_catalog(made_up(EXEC, target_types.REPLICAS))
    lifecycle.create(RANGE, replicas=2, target_type="made-up")
    lifecycle.start(RANGE)
    docker.containers[f"{PROJECT}-linux-target-2"] = "running"

    report = lifecycle.check_network_health(RANGE)

    assert report["status"] == "skipped"
    assert report["message"] == "Network health check skipped: target type 'made-up' can't ping other containers."
    assert "exec" not in [name for name, _ in docker.calls]


# ---- The step runner asks the target type how to run a command (1.8.1).


def scenario_with_steps(*steps, target_template="linux-ssh"):
    data = json.loads((EXAMPLES / "ssh-password-auth.json").read_text(encoding="utf-8"))
    data["target_template"] = target_template
    data["test_cases"] = [
        {"test_case_id": "tc-1", "action": "Check it.", "expected_outcome": "It passes.", "steps": list(steps)}
    ]
    return Scenario.model_validate(data)


def target_step(command, **fields):
    return {"action_type": "CLI_COMMAND", "command": command, "expected_exit_code": 0, **fields}


def test_steps_run_for_the_targets_type_and_tool_steps_for_none(docker, lifecycle):
    lifecycle.create(RANGE, tool_image="alpine:3.20", target_type="linux-ssh")
    environment = lifecycle.start(RANGE)
    scenario = scenario_with_steps(target_step("id"), target_step("nc -h", run_in="tool"))

    outcome = step_execution.execute_test_case(scenario.test_cases[0], environment, AttackerEventRecorder(RANGE))

    assert outcome.result == "pass"
    assert docker.step_targets == ["linux-ssh", None]


def test_a_step_on_a_type_that_cant_run_commands_errors_and_says_why(docker, lifecycle, target_type_catalog):
    target_type_catalog(made_up(target_types.TOOL))
    lifecycle.create(RANGE, target_type="made-up")
    environment = lifecycle.start(RANGE)
    scenario = scenario_with_steps(target_step("id"))

    outcome = step_execution.execute_test_case(scenario.test_cases[0], environment, AttackerEventRecorder(RANGE))

    assert outcome.result == "error"
    assert "target type 'made-up' can't run a scenario step's command" in outcome.observed


def test_the_real_step_runner_doesnt_ask_docker_for_a_type_that_cant_run_commands(monkeypatch):
    monkeypatch.setattr(step_execution, "DOCKER_COMMAND", ["no-such-docker-program"])

    ran = real_run_step("container", Step.model_validate(target_step("id")), target=made_up(target_types.TOOL))

    assert ran.problem.startswith("target type 'made-up' can't run a scenario step's command")
    assert ran.exit_code is None


# ---- A run is built as its scenario's target type, or the one it's given (1.8.1).


def save_example(conn, target_template="linux-basic"):
    data = json.loads((EXAMPLES / "ssh-password-auth.json").read_text(encoding="utf-8"))
    data["target_template"] = target_template
    scenario = Scenario.model_validate(data)
    save_scenario(conn, scenario)
    return scenario.scenario_id


@pytest.mark.parametrize("target_template", ["linux-basic", "linux-ssh"])
def test_a_run_is_built_as_its_scenarios_target_template(conn, target_template):
    scenario_id = save_example(conn, target_template)

    plan = build_test_plan(conn, scenario_id)

    assert plan.target_template == target_template
    assert get_run_detail(conn, plan.run_key).target_template == target_template


def test_a_run_given_another_target_template_records_it(conn):
    scenario_id = save_example(conn, "linux-ssh")

    plan = build_test_plan(conn, scenario_id, target_template="linux-basic", profile="lab")

    assert plan.target_template == "linux-basic"
    run = get_run_detail(conn, plan.run_key)
    assert run.target_template == "linux-basic"
    assert run.environment_config["profile"] == "lab"


def test_a_run_given_an_unknown_target_template_isnt_created(conn):
    scenario_id = save_example(conn)
    runs_before = conn.execute("SELECT count(*) FROM ocmer.scenario_executions").fetchone()[0]

    with pytest.raises(UnknownTargetType, match="unknown target type 'windows'"):
        build_test_plan(conn, scenario_id, target_template="windows")

    assert conn.execute("SELECT count(*) FROM ocmer.scenario_executions").fetchone()[0] == runs_before


def test_provisioning_builds_the_environment_as_the_plans_target_template(conn, docker, lifecycle):
    plan = build_test_plan(conn, save_example(conn, "linux-ssh"), run_key="run-20261201-120000-000001")

    environment = provision_environment(conn, plan, lifecycle, start=True)

    [env] = compose_up_environments(docker)
    assert env["TARGET_IMAGE"] == SSH_IMAGE
    assert environment["target_type"] == "linux-ssh"


# ---- The Janitor checks a range against its own type's baseline (1.8.1).


def test_a_baseline_is_the_target_types_own():
    baseline = load_baseline("lab", target_type="linux-ssh")

    assert baseline.target_type == "linux-ssh"
    assert baseline.manifest_path == REPO / "config" / "linux-ssh" / "lab" / "baseline" / "manifest.json"
    assert [process.command for process in baseline.processes] == ["/usr/sbin/sshd"]
    assert "/etc/ocmer/config/sshd.conf" in {file.target for file in baseline.config_files}
    # linux-basic's, as before.
    assert load_baseline("lab").manifest_path == REPO / "config" / "lab" / "baseline" / "manifest.json"


def test_a_baseline_for_an_unknown_type_or_one_without_baselines_is_refused(target_type_catalog):
    target_type_catalog(made_up(EXEC))

    with pytest.raises(BaselineError, match="unknown target type 'windows'"):
        load_baseline("baseline", target_type="windows")
    with pytest.raises(BaselineError, match="'made-up' can't be checked against a Scenario Janitor baseline"):
        load_baseline("baseline", target_type="made-up")


def test_the_janitor_uses_the_ranges_recorded_target_type():
    class Lifecycle:
        def status(self, range_id):
            return {
                "range_id": range_id,
                "status": "running",
                "target_type": "linux-ssh",
                "profile": "baseline",
                "containers": [{"name": f"{PROJECT}-linux-target-1", "status": "running", "role": "target"}],
            }

    _, baseline = scenario_janitor._status_and_baseline(RANGE, Lifecycle(), None, None, "verify")

    assert baseline.target_type == "linux-ssh"
    assert baseline.manifest_path == REPO / "config" / "linux-ssh" / "default" / "baseline" / "manifest.json"

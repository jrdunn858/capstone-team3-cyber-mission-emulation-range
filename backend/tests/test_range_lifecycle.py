"""The range lifecycle's Docker calls (5.4.5), with a fake Docker instead of the real one.

The fake and its docker and lifecycle fixtures are in conftest.py, so the run pipeline's tests use
them too.
"""

import json

import pytest

from conftest import DAEMON_DOWN
from ocmer.db.runs import STALE_KILL_SECONDS
from ocmer.services import range_lifecycle
from ocmer.services.kill_switch import Cleanup, TeardownUnavailable, tear_down_run
from ocmer.services.range_lifecycle import (
    DOCKER_BUILD_TIMEOUT_SECONDS,
    DOCKER_PULL_TIMEOUT_SECONDS,
    DOCKER_SLOW_TIMEOUT_SECONDS,
    DOCKER_TIMEOUT_SECONDS,
    InvalidRangeError,
    RangeOperationError,
)

RANGE = "run-0001"
PROJECT = f"ocmer-{RANGE}"
NETWORK = f"{PROJECT}-network"
CONTAINER = f"{PROJECT}-linux-target-1"


def test_every_docker_call_has_a_time_limit_that_suits_it(docker, lifecycle):
    docker.image = False

    lifecycle.create(RANGE)
    lifecycle.start(RANGE)
    lifecycle.status(RANGE)
    lifecycle.list()
    lifecycle.stop(RANGE)
    lifecycle.verify_teardown(RANGE)
    lifecycle.destroy(RANGE)

    assert docker.limits("compose build") == {DOCKER_BUILD_TIMEOUT_SECONDS}
    for command in ("compose up", "cp", "start", "stop"):
        assert docker.limits(command) == {DOCKER_SLOW_TIMEOUT_SECONDS}, command
    for command in ("ps", "network ls", "image inspect", "rm", "network rm"):
        assert docker.limits(command) == {DOCKER_TIMEOUT_SECONDS}, command


def test_a_call_that_times_out_is_reported_as_an_error(docker, lifecycle):
    docker.hang.add("ps")

    with pytest.raises(RangeOperationError, match=f"timed out after {DOCKER_TIMEOUT_SECONDS} seconds: docker ps"):
        lifecycle.status(RANGE)


def test_a_rollback_that_times_out_keeps_the_original_failure(docker, lifecycle):
    docker.fail.add("compose up")
    docker.after["compose up"] = lambda: docker.hang.update({"ps", "network ls", "rm", "network rm"})

    with pytest.raises(RangeOperationError, match="failed and was rolled back") as error:
        lifecycle.create(RANGE)

    assert DAEMON_DOWN in str(error.value)
    # Docker couldn't say whether the network is gone, so it isn't reported as gone.
    assert f"network {NETWORK!r}" in str(error.value)


def test_a_failed_start_stops_its_containers_within_the_slow_limit(docker, lifecycle):
    docker.containers[CONTAINER] = "exited"
    docker.fail.add("start")
    docker.after["start"] = lambda: docker.containers.update({CONTAINER: "running"})

    with pytest.raises(RangeOperationError, match="was rolled back"):
        lifecycle.start(RANGE)

    assert docker.limits("stop") == {DOCKER_SLOW_TIMEOUT_SECONDS}


def test_only_the_exact_network_counts(docker, lifecycle):
    docker.networks.add(f"{NETWORK}-other")

    assert lifecycle.verify_teardown(RANGE)["status"] == "clean"

    docker.networks.add(NETWORK)

    assert lifecycle.verify_teardown(RANGE)["leftover_network"] == NETWORK


@pytest.mark.parametrize("failure", ["hang", "fail"])
def test_a_failed_network_lookup_is_an_error_and_not_a_clean_result(docker, lifecycle, failure):
    getattr(docker, failure).add("network ls")

    with pytest.raises(RangeOperationError):
        lifecycle.verify_teardown(RANGE)


def test_listing_ranges_reports_a_docker_failure_instead_of_leaving_a_range_out(docker, lifecycle):
    docker.containers[CONTAINER] = "running"
    docker.fail.add("network ls")

    with pytest.raises(RangeOperationError):
        lifecycle.list()


def test_listing_ranges_still_leaves_out_a_bad_registry_entry(docker, lifecycle, tmp_path):
    (tmp_path / "ranges.json").write_text(json.dumps({"ranges": {"Not_Valid": {}}}), encoding="utf-8")

    assert lifecycle.list()["ranges"] == []


def test_reading_ranges_only_looks(docker, lifecycle, tmp_path):
    docker.containers[CONTAINER] = "running"
    docker.networks.add(NETWORK)

    lifecycle.list()
    lifecycle.status(RANGE)

    assert {name for name, _ in docker.calls} == {"ps", "network ls"}
    assert not (tmp_path / "ranges.json").exists()


# ---- The kill switch itself (1.5).


def test_kill_removes_containers_and_network_without_stopping_them(docker, lifecycle):
    docker.containers[CONTAINER] = "running"
    docker.networks.add(NETWORK)

    report = lifecycle.kill(RANGE)

    assert report["status"] == "killed"
    assert report["removed_containers"] == [CONTAINER]
    assert report["removed_network"] == NETWORK
    assert report["leftovers"] == {
        "status": "clean",
        "leftover_containers": [],
        "leftover_network": None,
    }
    # The instant delete button: no stop step before the removal.
    assert "stop" not in {name for name, _ in docker.calls}


def test_kill_without_an_environment_succeeds(docker, lifecycle):
    report = lifecycle.kill(RANGE)

    assert report["status"] == "killed"
    assert report["removed_containers"] == []
    assert report["removed_network"] is None
    assert report["leftovers"]["status"] == "clean"


def test_kill_tolerates_leftovers(docker, lifecycle):
    docker.containers[CONTAINER] = "running"
    docker.networks.add(NETWORK)
    docker.fail.add("rm")  # the removal fails; the kill carries on

    report = lifecycle.kill(RANGE)

    assert report["status"] == "killed"  # leftovers don't fail the kill
    assert report["removed_containers"] == []
    assert report["removed_network"] == NETWORK
    assert report["leftovers"]["status"] == "leftovers_found"
    assert report["leftovers"]["leftover_containers"] == [CONTAINER]
    assert report["leftovers"]["leftover_network"] is None


def test_kill_removes_a_range_registry_entry_only_when_clean(docker, lifecycle, tmp_path):
    docker.containers[CONTAINER] = "running"
    docker.networks.add(NETWORK)
    registry = tmp_path / "ranges.json"
    registry.write_text(json.dumps({"ranges": {RANGE: {"profile": "baseline"}}}), encoding="utf-8")

    docker.fail.add("rm")
    lifecycle.kill(RANGE)
    assert RANGE in json.loads(registry.read_text(encoding="utf-8"))["ranges"]

    docker.fail.clear()
    lifecycle.kill(RANGE)
    assert RANGE not in json.loads(registry.read_text(encoding="utf-8"))["ranges"]


# ---- What a kill's teardown (ocmer.services.kill_switch) does with these.


def test_a_kill_only_makes_quick_calls(docker, lifecycle):
    docker.containers[CONTAINER] = "running"
    docker.networks.add(NETWORK)

    assert tear_down_run(RANGE, lifecycle) == Cleanup("verified")
    assert {timeout for _, timeout in docker.calls} == {DOCKER_TIMEOUT_SECONDS}


def test_a_hung_docker_fails_a_kill_after_two_calls(docker, lifecycle):
    docker.hang.update({"ps", "network ls", "rm", "network rm"})

    with pytest.raises(TeardownUnavailable):
        tear_down_run(RANGE, lifecycle)

    assert [name for name, _ in docker.calls] == ["ps", "ps"]


def test_docker_hanging_during_the_removal_still_fails_a_kill_in_time(docker, lifecycle):
    docker.containers[CONTAINER] = "running"
    docker.networks.add(NETWORK)
    docker.after["rm"] = lambda: docker.hang.update({"ps", "network ls", "rm", "network rm"})

    with pytest.raises(TeardownUnavailable):
        tear_down_run(RANGE, lifecycle)

    timed_out = [name for name, _ in docker.calls[2:]]
    assert timed_out == ["rm", "network rm", "ps", "ps"]
    assert len(timed_out) * DOCKER_TIMEOUT_SECONDS < STALE_KILL_SECONDS


def test_a_network_lookup_failing_after_the_removal_is_not_recorded_as_verified(docker, lifecycle):
    docker.containers[CONTAINER] = "running"
    docker.networks.add(NETWORK)
    docker.after["network rm"] = lambda: docker.fail.add("network ls")

    with pytest.raises(TeardownUnavailable):
        tear_down_run(RANGE, lifecycle)


def test_a_clean_kill_does_not_run_the_normal_teardown(docker, lifecycle):
    docker.containers[CONTAINER] = "running"
    docker.networks.add(NETWORK)

    assert tear_down_run(RANGE, lifecycle) == Cleanup("verified")

    commands = [name for name, _ in docker.calls]
    assert commands.count("rm") == 1  # the kill's removal only
    assert commands.count("network rm") == 1


def test_leftovers_are_routed_through_the_normal_teardown(docker, lifecycle):
    docker.containers[CONTAINER] = "running"
    docker.networks.add(NETWORK)
    docker.fail.add("rm")  # the kill's removal fails
    docker.after["network rm"] = lambda: docker.fail.discard("rm")  # the teardown's succeeds

    assert tear_down_run(RANGE, lifecycle) == Cleanup("verified")

    commands = [name for name, _ in docker.calls]
    assert commands.count("rm") == 2  # the kill's failed try, then the normal teardown's
    assert docker.containers == {}  # the normal teardown removed the residue


def test_leftovers_the_normal_teardown_cant_remove_are_reported(docker, lifecycle):
    docker.containers[CONTAINER] = "running"
    docker.networks.add(NETWORK)
    docker.fail.add("rm")  # both the kill's and the teardown's removal fail

    assert tear_down_run(RANGE, lifecycle) == Cleanup(
        "failed", f"Still present after teardown: container {CONTAINER}."
    )


def test_residue_that_vanished_before_the_teardown_leaves_no_registry_entry(docker, lifecycle, tmp_path):
    registry = tmp_path / "ranges.json"
    registry.write_text(json.dumps({"ranges": {RANGE: {"profile": "baseline"}}}), encoding="utf-8")
    docker.networks.add(NETWORK)
    docker.fail.add("network rm")  # the kill can't remove the network, so it keeps the registry entry
    lookups = []

    def network_lookup():
        lookups.append(True)
        if len(lookups) == 3:  # the teardown's first lookup: the network has gone by itself
            docker.networks.discard(NETWORK)

    docker.after["network ls"] = network_lookup

    assert tear_down_run(RANGE, lifecycle) == Cleanup("verified")
    assert RANGE not in json.loads(registry.read_text(encoding="utf-8"))["ranges"]
    assert RANGE not in [item["range_id"] for item in lifecycle.list()["ranges"]]  # not left "missing"


def test_only_what_remains_after_a_partial_teardown_is_named(docker, lifecycle):
    docker.containers[CONTAINER] = "running"
    docker.networks.add(NETWORK)
    docker.fail.update({"rm", "network rm"})  # the kill's removals both fail
    docker.after["network rm"] = lambda: docker.fail.discard("rm")  # the teardown's container removal works

    assert tear_down_run(RANGE, lifecycle) == Cleanup(
        "failed", f"Still present after teardown: network {NETWORK}."
    )
    assert docker.containers == {}  # the teardown did remove the container


# ---- Repeated kills (1.5.6): no error, no second cleanup.


def test_a_second_kill_of_an_already_killed_environment_runs_no_second_cleanup(docker, lifecycle):
    docker.containers[CONTAINER] = "running"
    docker.networks.add(NETWORK)

    assert tear_down_run(RANGE, lifecycle) == Cleanup("verified")
    assert tear_down_run(RANGE, lifecycle) == Cleanup("verified")  # no error, nothing left to do

    commands = [name for name, _ in docker.calls]
    assert commands.count("rm") == 1  # only the first kill removed anything
    assert commands.count("network rm") == 1


def test_a_repeated_kill_retries_leftover_residue_and_converges(docker, lifecycle):
    docker.containers[CONTAINER] = "running"
    docker.networks.add(NETWORK)
    docker.fail.add("rm")  # the removal fails during the first kill and its teardown

    assert tear_down_run(RANGE, lifecycle) == Cleanup(
        "failed", f"Still present after teardown: container {CONTAINER}."
    )

    docker.fail.clear()  # whatever blocked the removal is gone
    assert tear_down_run(RANGE, lifecycle) == Cleanup("verified")
    assert docker.containers == {}


# ---- The tool container (2.6.2): any Docker image, next to the targets on the range's network.

TOOL_IMAGE = "alpine:3.20"
TOOL = f"{PROJECT}-tool-1"
SECOND = f"{PROJECT}-linux-target-2"


def compose_up(docker):
    """compose up's command line and environment."""
    return next((cmd, env) for cmd, env in docker.commands if cmd[1] == "compose" and "up" in cmd)


def test_a_tool_image_adds_a_tool_container_on_the_range_network(docker, lifecycle, tmp_path):
    report = lifecycle.create(RANGE, tool_image=TOOL_IMAGE)

    _, env = compose_up(docker)
    assert env["COMPOSE_PROFILES"] == "tool"  # compose.yaml's tool service
    assert env["TOOL_IMAGE"] == TOOL_IMAGE
    assert env["TARGET_NETWORK"] == NETWORK  # the targets' internal network, the only one it joins
    assert report["containers"] == [CONTAINER, TOOL]
    assert report["tool_container"] == TOOL
    assert report["tool_image"] == TOOL_IMAGE
    registry = json.loads((tmp_path / "ranges.json").read_text(encoding="utf-8"))
    assert registry["ranges"][RANGE]["tool_image"] == TOOL_IMAGE


def test_the_profile_config_is_copied_into_the_targets_only(docker, lifecycle):
    lifecycle.create(RANGE, profile="lab", tool_image=TOOL_IMAGE)

    assert [cmd[-1] for cmd, _ in docker.commands if cmd[1] == "cp"] == [f"{CONTAINER}:/etc/"]


def test_without_a_tool_image_there_is_no_tool_container(docker, lifecycle, tmp_path, monkeypatch):
    # Even when the backend's own environment would turn the tool's profile on.
    monkeypatch.setenv("COMPOSE_PROFILES", "tool")
    monkeypatch.setenv("TOOL_IMAGE", TOOL_IMAGE)

    report = lifecycle.create(RANGE)

    _, env = compose_up(docker)
    assert env["COMPOSE_PROFILES"] == ""
    assert "TOOL_IMAGE" not in env
    assert report["containers"] == [CONTAINER]
    assert report["tool_container"] is None
    assert report["tool_image"] is None
    assert "tool_image" not in json.loads((tmp_path / "ranges.json").read_text(encoding="utf-8"))["ranges"][RANGE]
    assert "pull" not in {name for name, _ in docker.calls}


def test_a_tool_image_this_computer_lacks_is_downloaded_first(docker, lifecycle):
    docker.missing_images.add(TOOL_IMAGE)

    lifecycle.create(RANGE, tool_image=TOOL_IMAGE)

    commands = [name for name, _ in docker.calls]
    assert commands.index("pull") < commands.index("compose up")
    assert ["docker", "pull", TOOL_IMAGE] in [cmd for cmd, _ in docker.commands]
    assert docker.limits("pull") == {DOCKER_PULL_TIMEOUT_SECONDS}


def test_a_tool_image_already_here_is_not_downloaded(docker, lifecycle):
    lifecycle.create(RANGE, tool_image=TOOL_IMAGE)

    assert "pull" not in {name for name, _ in docker.calls}


def test_a_tool_image_that_cant_be_downloaded_fails_before_anything_is_created(docker, lifecycle):
    docker.missing_images.add(TOOL_IMAGE)
    docker.fail.add("pull")

    with pytest.raises(RangeOperationError, match="tool image 'alpine:3.20' isn't on this computer") as error:
        lifecycle.create(RANGE, tool_image=TOOL_IMAGE)

    assert DAEMON_DOWN in str(error.value)  # Docker's own words
    assert "compose up" not in {name for name, _ in docker.calls}
    assert docker.containers == {}
    assert docker.networks == set()


@pytest.mark.parametrize("tool_image", ["", "-h", "--all-tags", "Alpine", "alpine;id", 3])
def test_a_tool_image_that_isnt_an_image_name_never_reaches_docker(docker, lifecycle, tool_image):
    with pytest.raises(InvalidRangeError, match="tool_image must be a Docker image name"):
        lifecycle.create(RANGE, tool_image=tool_image)

    assert docker.calls == []


def test_start_and_status_say_which_container_is_the_tool(docker, lifecycle):
    lifecycle.create(RANGE, tool_image=TOOL_IMAGE)

    started = lifecycle.start(RANGE)
    status = lifecycle.status(RANGE)

    expected = [
        {"name": CONTAINER, "status": "running", "role": "target"},
        {"name": TOOL, "status": "running", "role": "tool"},
    ]
    assert started["containers"] == expected
    assert status["containers"] == expected
    assert status["tool_image"] == TOOL_IMAGE
    assert status["replicas"] == 1


def test_a_range_without_a_tool_reports_none(docker, lifecycle):
    lifecycle.create(RANGE)

    status = lifecycle.status(RANGE)

    assert status["tool_image"] is None
    assert [entry["role"] for entry in status["containers"]] == ["target"]


def test_a_range_missing_from_the_registry_still_reports_its_tool(docker, lifecycle):
    docker.containers.update({CONTAINER: "running", TOOL: "running"})
    docker.tools[TOOL] = TOOL_IMAGE
    docker.networks.add(NETWORK)

    status = lifecycle.status(RANGE)

    assert status["replicas"] == 1  # the tool isn't a target
    assert status["tool_image"] == TOOL_IMAGE


def test_a_range_with_a_tool_is_listed_once(docker, lifecycle):
    lifecycle.create(RANGE, tool_image=TOOL_IMAGE)

    assert [(entry["range_id"], entry["containers"]) for entry in lifecycle.list()["ranges"]] == [(RANGE, 2)]


def test_a_tool_container_that_stops_at_once_points_at_its_image(docker, lifecycle):
    lifecycle.create(RANGE, tool_image=TOOL_IMAGE)

    def exits_at_once():
        if docker.containers.get(TOOL) == "running":
            docker.containers[TOOL] = "exited"

    docker.after["ps"] = exits_at_once

    with pytest.raises(RangeOperationError, match="its image needs sleep"):
        lifecycle.start(RANGE)


def test_a_tool_image_without_sleep_gets_a_hint():
    detail = 'OCI runtime create failed: exec: "sleep": executable file not found in $PATH'

    assert "its image needs sleep" in range_lifecycle._failure_hint(detail)


def test_the_network_check_pings_the_tool_from_each_target_and_never_from_the_tool(docker, lifecycle):
    docker.containers.update({CONTAINER: "running", SECOND: "running", TOOL: "running"})
    docker.networks.add(NETWORK)

    report = lifecycle.check_network_health(RANGE)

    pings = [cmd[2:] for cmd, _ in docker.commands if cmd[1] == "exec"]
    assert pings == [
        [CONTAINER, "ping", "-c", "1", "-W", "2", SECOND],
        [CONTAINER, "ping", "-c", "1", "-W", "2", TOOL],
        [SECOND, "ping", "-c", "1", "-W", "2", TOOL],
    ]
    assert report["status"] == "passed"
    assert report["pairs_tested"] == 3


def test_the_tool_never_pings_even_when_its_name_sorts_first(docker, lifecycle):
    # Compose's names put the tool last, so it's the role that decides, not the order.
    target = f"{PROJECT}-zz-linux-target-1"
    docker.containers.update({TOOL: "running", target: "running"})
    docker.networks.add(NETWORK)

    lifecycle.check_network_health(RANGE)

    assert [cmd[2:] for cmd, _ in docker.commands if cmd[1] == "exec"] == [
        [target, "ping", "-c", "1", "-W", "2", TOOL]
    ]


def test_one_target_and_its_tool_are_one_pair(docker, lifecycle):
    docker.containers.update({CONTAINER: "running", TOOL: "running"})
    docker.networks.add(NETWORK)

    assert lifecycle.check_network_health(RANGE)["pairs_tested"] == 1


def test_reset_recreates_the_tool_container_from_the_same_image(docker, lifecycle):
    lifecycle.create(RANGE, tool_image=TOOL_IMAGE)
    lifecycle.start(RANGE)
    docker.commands.clear()

    report = lifecycle.reset(RANGE, start=True)

    assert report["tool_image"] == TOOL_IMAGE
    assert compose_up(docker)[1]["TOOL_IMAGE"] == TOOL_IMAGE
    assert docker.containers == {CONTAINER: "running", TOOL: "running"}


def test_reset_without_a_registry_entry_keeps_the_tool_and_counts_only_targets(docker, lifecycle):
    docker.containers.update({CONTAINER: "running", TOOL: "running"})
    docker.tools[TOOL] = TOOL_IMAGE
    docker.networks.add(NETWORK)

    report = lifecycle.reset(RANGE)

    assert report["replicas"] == 1
    assert report["tool_image"] == TOOL_IMAGE
    cmd, env = compose_up(docker)
    assert cmd[cmd.index("--scale") + 1] == "linux-target=1"
    assert env["TOOL_IMAGE"] == TOOL_IMAGE


def test_destroy_and_the_teardown_check_include_the_tool_container(docker, lifecycle):
    lifecycle.create(RANGE, tool_image=TOOL_IMAGE)

    assert [entry["name"] for entry in lifecycle.verify_teardown(RANGE)["leftover_containers"]] == [CONTAINER, TOOL]
    assert lifecycle.destroy(RANGE)["removed_containers"] == [CONTAINER, TOOL]
    assert lifecycle.verify_teardown(RANGE)["status"] == "clean"


def test_a_kill_removes_the_tool_container_too(docker, lifecycle):
    lifecycle.create(RANGE, tool_image=TOOL_IMAGE)
    lifecycle.start(RANGE)

    report = lifecycle.kill(RANGE)

    assert report["removed_containers"] == [CONTAINER, TOOL]
    assert report["leftovers"]["status"] == "clean"


# ---- The range registry is always whole (5.14.3).


def test_a_registry_write_that_fails_leaves_the_registry_as_it_was(docker, lifecycle, tmp_path, monkeypatch):
    lifecycle.create(RANGE)
    registry = tmp_path / "ranges.json"
    before = registry.read_text(encoding="utf-8")

    def swap_fails(source, target):
        raise OSError("No space left on device")

    monkeypatch.setattr(range_lifecycle.os, "replace", swap_fails)

    with pytest.raises(OSError, match="No space left"):
        lifecycle.start(RANGE)  # stamps its start time in the registry

    # Written in place, the registry would have been emptied first, and every range's entry lost.
    assert registry.read_text(encoding="utf-8") == before
    assert [path.name for path in tmp_path.iterdir() if path.name.endswith(".tmp")] == []


def test_a_registry_swap_windows_refuses_for_a_moment_is_tried_again(docker, lifecycle, tmp_path, monkeypatch):
    real_replace = range_lifecycle.os.replace
    refusals = [PermissionError("The process cannot access the file because it is being used")]

    def replace(source, target):
        if refusals:
            raise refusals.pop()
        real_replace(source, target)

    monkeypatch.setattr(range_lifecycle.os, "replace", replace)
    monkeypatch.setattr(range_lifecycle, "_REGISTRY_REPLACE_RETRY_SECONDS", 0)

    lifecycle.create(RANGE)

    registry = json.loads((tmp_path / "ranges.json").read_text(encoding="utf-8"))
    assert list(registry["ranges"]) == [RANGE]

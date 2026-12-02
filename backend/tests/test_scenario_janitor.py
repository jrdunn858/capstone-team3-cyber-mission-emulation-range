"""Baseline verification and in-place cleanup (story 1.6), with fakes.

Most tests fake the container inspection and mutation helpers: what they test is that every
manifest entry, the profile's copied config and the file changes become the right checks, that
the report names container and item on a failure, and that the cleanup turns the same findings
into the right actions — killing, deleting, restoring and starting — confirming each one, and
reporting honestly when something wouldn't be fixed. The cleanup's final phase is the
verification itself (1.6.7): the same checks re-run on the cleaned targets say whether it
succeeded, on already-clean and modified targets alike (1.6.9). Every action as it's made, every
failed check and every outcome goes on the janitor's log trail (1.6.8), also when the cleanup
stops part-way. A run's environment is only cleaned once its run has ended. The tests under
"Talking to Docker" run the helpers themselves against the shared FakeDocker (conftest.py),
answering as real Docker does, including when a target stops or Docker fails during the check.
Nothing here reaches real Docker; the few database tests use the test PostgreSQL.
"""

import hashlib
import json
import logging
import sys
from pathlib import Path

import psycopg
import pytest

from conftest import DAEMON_DOWN, FakeDocker
from ocmer.config import settings
from ocmer.db.approvals import decide_plan
from ocmer.db.runs import create_run_for_scenario
from ocmer.db.scenarios import save_scenario
from ocmer.db.setup import prepare_database
from ocmer.services import range_lifecycle
from ocmer.services import scenario_janitor as janitor
from ocmer.services.range_lifecycle import DOCKER_TIMEOUT_SECONDS, RangeNotFoundError, RangeOperationError
from ocmer.services.scenario_janitor import (
    BaselineError,
    ManagedFile,
    RunStillActiveError,
    cleanup_range,
    load_baseline,
    verify_baseline,
)

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import cleanup_range as cleanup_range_cli  # noqa: E402
from scripts import verify_baseline as verify_baseline_cli  # noqa: E402

TARGET = "ocmer-range-001-linux-target-1"
SECOND = "ocmer-range-001-linux-target-2"
RUN = "run-20261121-120000-000001"
"""A run's environment ID, in the format the run pipeline gives them."""

REFUSED = "mkdir: cannot create directory '/etc/ocmer/config': Not a directory"
"""What Docker answers when a scenario replaced the config folder with a file and the cleanup
tries to make it again, as on Docker Desktop."""


class TargetDocker(FakeDocker):
    """The shared FakeDocker, also answering docker exec and docker diff the way real Docker does.

    exec answers exec_output for a running container, and diff answers diffs[container]. A missing
    container, or for exec one that isn't running, gets Docker's own error with exit code 1, as on
    Docker Desktop. exec_errors[marker] makes an exec whose script contains marker fail the way a
    command inside a running target does, as (exit code, stderr).
    """

    def __init__(self):
        super().__init__()
        self.exec_output = ""
        self.exec_errors = {}
        self.diffs = {}
        self.commands = []  # every docker command's full argument list, e.g. the cleanup's scripts

    def _answer(self, command, cmd):
        self.commands.append(cmd)
        if command not in ("exec", "diff"):
            return super()._answer(command, cmd)
        container = cmd[2]
        state = self.containers.get(container)
        if state is None:
            return 1, "", f"Error response from daemon: No such container: {container}"
        if command == "exec":
            if state != "running":
                return 1, "", f"Error response from daemon: container {container} is not running"
            for marker, (code, stderr) in self.exec_errors.items():
                if marker in cmd[-1]:
                    return code, "", stderr
            return 0, self.exec_output, ""
        return 0, self.diffs.get(container, ""), ""


@pytest.fixture(autouse=True)
def docker(docker, monkeypatch):
    """conftest's docker fixture with a TargetDocker in place, so no test here can reach real Docker."""
    fake = TargetDocker()
    monkeypatch.setattr(range_lifecycle.subprocess, "run", fake)
    return fake


class FakeLifecycle:
    """Answers status() with the containers and profile the test sets up."""

    def __init__(self, containers=(TARGET,), profile="baseline"):
        self.containers = containers
        self.profile = profile

    def status(self, range_id):
        return {
            "range_id": range_id,
            "status": "running",
            "active": True,
            "profile": self.profile,
            "replicas": len(self.containers),
            "containers": [{"name": name, "status": "running"} for name in self.containers],
        }


def sha256(content):
    return hashlib.sha256(content.encode()).hexdigest()


def write_baseline(tmp_path, manifest, files=None):
    """Write a baseline manifest (and its file copies) and return the manifest path."""
    baseline_dir = tmp_path / "baseline"
    baseline_dir.mkdir(exist_ok=True)
    (baseline_dir / "manifest.json").write_text(json.dumps(manifest))
    for relative, content in (files or {}).items():
        copy = baseline_dir / relative
        copy.parent.mkdir(parents=True, exist_ok=True)
        copy.write_bytes(content.encode())  # exact bytes: no platform newline translation
    return baseline_dir / "manifest.json"


def fresh_config_digests(profile="baseline"):
    """What a fresh target's copy of the profile config hashes to: the host's own files."""
    return {file.target: file.sha256 for file in load_baseline(profile).config_files}


def fake_inspection(
    monkeypatch, snapshot=None, digests=None, owner_modes=None, globs=None, changes=None, profile="baseline"
):
    """Point every container inspection at canned answers, keyed by target or pattern.

    By default the target is fresh: its copy of the profile config matches the host's, and
    nothing else changed since the image.
    """
    digests = {**fresh_config_digests(profile), **(digests or {})}
    monkeypatch.setattr(janitor, "_process_snapshot", lambda container: snapshot or {})
    monkeypatch.setattr(janitor, "_file_digest", lambda container, target: digests.get(target))
    monkeypatch.setattr(janitor, "_file_owner_mode", lambda container, target: (owner_modes or {}).get(target))
    monkeypatch.setattr(janitor, "_glob", lambda container, pattern: (globs or {}).get(pattern, []))
    monkeypatch.setattr(janitor, "_filesystem_changes", lambda container: changes or [])


def failed_checks(report):
    return [
        check
        for container in report["containers"]
        for check in container["checks"]
        if check["status"] == "fail"
    ]


def fake_cleaning(
    monkeypatch,
    snapshot=None,
    digests=None,
    owner_modes=None,
    globs=None,
    changes=None,
    profile="baseline",
    apply=True,
    refuse=None,
):
    """Fake the container as the cleanup sees it, and the cleanup's mutations.

    Each container gets its own copy of the configured answers, as the real helpers
    read each target separately; commands are stripped as the real snapshot does.
    ``changes`` feeds the cleanup's final verification (its ``docker diff`` check),
    empty by default: nothing else changed since the image.
    The cleanup's mutations are recorded in the returned state ("killed", "deleted",
    "restored", "started", and "events" in the order they happened) and, with
    apply=True (the default), they land on the container they were aimed at: killed
    PIDs leave the snapshot, deleted paths leave the globs, a restored file matches
    its baseline again (with its mode as ``stat`` prints it), and a started process
    shows up in the next snapshot. With apply=False nothing lands, so the cleanup's
    confirmations fail — what the report does then is the point of those tests.
    ``refuse`` maps a step ("kill", "delete", "restore", "start") to Docker's reason:
    that step fails the way a refused Docker call does, and nothing lands.
    """
    per_container: dict[str, dict] = {}

    def answers(container):
        if container not in per_container:
            per_container[container] = {
                "snapshot": {pid: command.strip() for pid, command in (snapshot or {}).items()},
                "digests": {**fresh_config_digests(profile), **(digests or {})},
                "owner_modes": dict(owner_modes or {}),
                "globs": {pattern: list(paths) for pattern, paths in (globs or {}).items()},
                "changes": list(changes or []),
            }
        return per_container[container]

    state = {"killed": [], "deleted": [], "restored": [], "started": [], "events": []}
    monkeypatch.setattr(janitor, "_process_snapshot", lambda container: dict(answers(container)["snapshot"]))
    monkeypatch.setattr(janitor, "_file_digest", lambda container, target: answers(container)["digests"].get(target))
    monkeypatch.setattr(janitor, "_file_owner_mode", lambda container, target: answers(container)["owner_modes"].get(target))
    monkeypatch.setattr(janitor, "_glob", lambda container, pattern: list(answers(container)["globs"].get(pattern, [])))
    monkeypatch.setattr(janitor, "_filesystem_changes", lambda container: list(answers(container)["changes"]))

    def refused(step, container):
        """Fail like Docker refusing the step, when the test says so; nothing lands then."""
        reason = (refuse or {}).get(step)
        if reason is not None:
            raise janitor._DockerCallError(f"cannot clean container {container}: {reason}", reason)

    def kill(container, pids):
        state["killed"].extend(pids)
        state["events"].append(("kill", container))
        refused("kill", container)
        if apply:
            for pid in pids:
                answers(container)["snapshot"].pop(pid, None)

    def delete(container, paths):
        state["deleted"].extend(paths)
        state["events"].append(("delete", container))
        refused("delete", container)
        if apply:
            for found in answers(container)["globs"].values():
                found[:] = [path for path in found if path not in paths]

    def restore(container, file):
        state["restored"].append((container, file.target))
        state["events"].append(("restore", container))
        refused("restore", container)
        if apply:
            answers(container)["digests"][file.target] = file.sha256
            if file.owner is not None or file.mode is not None:
                # As stat prints them: "644" for a declared "0644".
                mode = format(int(file.mode, 8), "o") if file.mode is not None else "644"
                answers(container)["owner_modes"][file.target] = (file.owner or "root:root", mode)

    def start(container, command):
        state["started"].append((container, command))
        state["events"].append(("start", container))
        refused("start", container)
        if apply:  # a started process shows up in the next snapshot, under a fresh fake PID
            answers(container)["snapshot"][900 + len(state["started"])] = command.strip()

    monkeypatch.setattr(janitor, "_kill_processes", kill)
    monkeypatch.setattr(janitor, "_delete_paths", delete)
    monkeypatch.setattr(janitor, "_restore_file", restore)
    monkeypatch.setattr(janitor, "_start_process", start)
    return state


def failed_actions(report):
    return [
        action
        for container in report["containers"]
        for action in container["actions"]
        if action["status"] == "fail"
    ]


FRESH_DIFF = [
    ("changed", "/etc"),
    ("added", "/etc/ocmer"),
    ("added", "/etc/ocmer/config"),
    ("added", "/etc/ocmer/config/baseline"),
    ("added", "/etc/ocmer/config/baseline/manifest.json"),
    ("added", "/etc/ocmer/config/target.conf"),
]
"""docker diff of a freshly created baseline target, as real Docker gave it: only the copied config."""


# ---- A clean target


def test_a_fresh_target_matches_the_baseline(tmp_path, monkeypatch):
    manifest = write_baseline(tmp_path, {"files": [], "processes": [], "artifacts": ["/tmp/*"]})
    fake_inspection(monkeypatch, globs={"/tmp/*": []}, changes=FRESH_DIFF)

    report = verify_baseline("range-001", lifecycle=FakeLifecycle(), manifest_path=manifest)

    assert report["status"] == "clean"
    assert report["checks"]["failed"] == 0
    assert report["message"] == "Environment matches the baseline."


def test_every_container_is_checked(tmp_path, monkeypatch):
    manifest = write_baseline(tmp_path, {"files": [], "processes": [], "artifacts": []})
    fake_inspection(monkeypatch)

    def snapshot(container):
        return {123: "sleep 5000"} if container.endswith("-2") else {}

    monkeypatch.setattr(janitor, "_process_snapshot", snapshot)
    lifecycle = FakeLifecycle(containers=(TARGET, "ocmer-range-001-linux-target-2"))

    report = verify_baseline("range-001", lifecycle=lifecycle, manifest_path=manifest)

    assert report["status"] == "dirty"
    assert [c["status"] for c in report["containers"]] == ["clean", "dirty"]
    assert report["checks"]["failed"] == 1


# ---- Files


def test_a_file_that_matches_the_baseline_copy_passes(tmp_path, monkeypatch):
    content = "target message: baseline\n"
    manifest = write_baseline(
        tmp_path,
        {"files": [{"source": "files/etc/target.conf", "target": "/etc/target.conf"}]},
        files={"files/etc/target.conf": content},
    )
    fake_inspection(monkeypatch, digests={"/etc/target.conf": sha256(content)})

    report = verify_baseline("range-001", lifecycle=FakeLifecycle(), manifest_path=manifest)

    assert report["status"] == "clean"
    assert failed_checks(report) == []


def test_a_modified_file_is_reported(tmp_path, monkeypatch):
    manifest = write_baseline(
        tmp_path,
        {"files": [{"source": "files/etc/target.conf", "target": "/etc/target.conf"}]},
        files={"files/etc/target.conf": "original\n"},
    )
    fake_inspection(
        monkeypatch,
        digests={"/etc/target.conf": sha256("tampered\n")},
        changes=[("changed", "/etc"), ("changed", "/etc/target.conf")],  # named by the file check only
    )

    report = verify_baseline("range-001", lifecycle=FakeLifecycle(), manifest_path=manifest)

    [failure] = failed_checks(report)
    assert failure["check"] == "file"
    assert failure["target"] == "/etc/target.conf"
    assert failure["detail"] == "content differs from the baseline copy"


def test_a_missing_file_is_reported(tmp_path, monkeypatch):
    manifest = write_baseline(
        tmp_path,
        {"files": [{"source": "files/etc/target.conf", "target": "/etc/target.conf"}]},
        files={"files/etc/target.conf": "original\n"},
    )
    fake_inspection(monkeypatch)  # no digest: the file is not there

    report = verify_baseline("range-001", lifecycle=FakeLifecycle(), manifest_path=manifest)

    [failure] = failed_checks(report)
    assert failure["detail"] == "missing from the target"


def test_owner_and_mode_are_checked_when_declared(tmp_path, monkeypatch):
    content = "config\n"
    manifest = write_baseline(
        tmp_path,
        {
            "files": [
                {"source": "files/a.conf", "target": "/etc/a.conf", "owner": "root:root", "mode": "0644"},
                {"source": "files/b.conf", "target": "/etc/b.conf", "owner": "root:root", "mode": "0644"},
            ]
        },
        files={"files/a.conf": content, "files/b.conf": content},
    )
    fake_inspection(
        monkeypatch,
        digests={"/etc/a.conf": sha256(content), "/etc/b.conf": sha256(content)},
        owner_modes={"/etc/a.conf": ("root:root", "644"), "/etc/b.conf": ("nobody:nogroup", "777")},
    )

    report = verify_baseline("range-001", lifecycle=FakeLifecycle(), manifest_path=manifest)

    [failure] = failed_checks(report)
    assert failure["check"] == "file_metadata"
    assert failure["target"] == "/etc/b.conf"
    assert failure["detail"] == "owner nobody:nogroup, expected root:root; mode 777, expected 0644"


# ---- The profile config, and anything else changed since the image


def test_every_file_in_the_profile_config_is_checked(tmp_path, monkeypatch):
    """The checks come from the profile's config folder, as the lifecycle copies it in: nothing to declare."""
    monkeypatch.setattr(settings, "compose_file", tmp_path / "compose.yaml")
    config = tmp_path / "config" / "default"
    (config / "baseline").mkdir(parents=True)
    (config / "baseline" / "manifest.json").write_text("{}")
    (config / "target.conf").write_text("profile=baseline\n")
    (config / "extra").mkdir()
    (config / "extra" / "motd").write_text("hello\n")

    baseline = load_baseline("baseline")

    assert {file.target: file.label for file in baseline.config_files} == {
        "/etc/ocmer/config/baseline/manifest.json": "config/default/baseline/manifest.json",
        "/etc/ocmer/config/extra/motd": "config/default/extra/motd",
        "/etc/ocmer/config/target.conf": "config/default/target.conf",
    }


def test_a_changed_profile_config_is_reported(tmp_path, monkeypatch):
    """The lifecycle copies the config in, so a scenario can change it; that's a difference."""
    manifest = write_baseline(tmp_path, {})
    fake_inspection(monkeypatch, digests={"/etc/ocmer/config/target.conf": sha256("profile=lab\n")})

    report = verify_baseline("range-001", lifecycle=FakeLifecycle(), manifest_path=manifest)

    [failure] = failed_checks(report)
    assert failure["check"] == "config_file"
    assert failure["target"] == "/etc/ocmer/config/target.conf"
    assert failure["detail"] == "content differs from config/default/target.conf"


def test_files_changed_anywhere_else_are_reported_once_each(tmp_path, monkeypatch):
    manifest = write_baseline(tmp_path, {})
    changes = FRESH_DIFF + [
        ("changed", "/root"),
        ("added", "/root/.ssh"),
        ("added", "/root/.ssh/authorized_keys"),
        ("changed", "/tmp"),
        ("added", "/tmp/.hidden"),
        ("changed", "/usr/bin"),
        ("deleted", "/usr/bin/ping"),
        ("added", "/etc/ocmer/config/extra.conf"),
    ]
    fake_inspection(monkeypatch, changes=changes)

    report = verify_baseline("range-001", lifecycle=FakeLifecycle(), manifest_path=manifest)

    [failure] = failed_checks(report)
    assert failure["check"] == "filesystem"
    assert failure["changes"] == [
        {"path": "/root/.ssh/authorized_keys", "change": "added"},
        {"path": "/tmp/.hidden", "change": "added"},
        {"path": "/usr/bin/ping", "change": "deleted"},
        {"path": "/etc/ocmer/config/extra.conf", "change": "added"},
    ]
    assert failure["detail"].startswith("/root/.ssh/authorized_keys (added), /tmp/.hidden (added), ")


def test_a_long_list_of_changes_is_shortened_in_the_detail(tmp_path, monkeypatch):
    manifest = write_baseline(tmp_path, {})
    fake_inspection(monkeypatch, changes=[("added", f"/var/lib/leftover/{n}") for n in range(12)])

    report = verify_baseline("range-001", lifecycle=FakeLifecycle(), manifest_path=manifest)

    [failure] = failed_checks(report)
    assert len(failure["changes"]) == 12
    assert failure["detail"].endswith("/var/lib/leftover/9 (added), and 2 more")


def test_an_artifact_is_named_once(tmp_path, monkeypatch):
    """A leftover file an artifact pattern matched isn't reported again as a file change."""
    manifest = write_baseline(tmp_path, {"artifacts": ["/tmp/*"]})
    fake_inspection(
        monkeypatch,
        globs={"/tmp/*": ["/tmp/attack-log.txt"]},
        changes=FRESH_DIFF + [("changed", "/tmp"), ("added", "/tmp/attack-log.txt")],
    )

    report = verify_baseline("range-001", lifecycle=FakeLifecycle(), manifest_path=manifest)

    [failure] = failed_checks(report)
    assert failure["check"] == "artifact"


# ---- Processes


def test_a_declared_process_must_be_running(tmp_path, monkeypatch):
    manifest = write_baseline(
        tmp_path,
        {"processes": [{"name": "target-agent", "command": "python3 /opt/agent.py"}]},
    )
    fake_inspection(monkeypatch, snapshot={80: "python3 /opt/agent.py "})

    report = verify_baseline("range-001", lifecycle=FakeLifecycle(), manifest_path=manifest)

    assert report["status"] == "clean"
    assert failed_checks(report) == []


def test_a_declared_process_that_is_not_running_is_reported(tmp_path, monkeypatch):
    manifest = write_baseline(
        tmp_path,
        {"processes": [{"name": "target-agent", "command": "python3 /opt/agent.py"}]},
    )
    fake_inspection(monkeypatch)

    report = verify_baseline("range-001", lifecycle=FakeLifecycle(), manifest_path=manifest)

    [failure] = failed_checks(report)
    assert failure["check"] == "process"
    assert failure["name"] == "target-agent"
    assert "is not running" in failure["detail"]


def test_a_stray_process_is_reported_with_its_pid_and_command(tmp_path, monkeypatch):
    manifest = write_baseline(tmp_path, {})
    fake_inspection(monkeypatch, snapshot={123: "sleep 5000"})

    report = verify_baseline("range-001", lifecycle=FakeLifecycle(), manifest_path=manifest)

    [failure] = failed_checks(report)
    assert failure["check"] == "stray_process"
    assert failure["pid"] == 123
    assert failure["command"] == "sleep 5000"


def test_an_expected_absent_process_is_named_not_doubled(tmp_path, monkeypatch):
    """A known leftover is reported by its own check, not again as a stray."""
    manifest = write_baseline(
        tmp_path,
        {"processes": [{"name": "leftover-listener", "command": "nc -lvnp 4444", "expect": "absent"}]},
    )
    fake_inspection(monkeypatch, snapshot={99: "nc -lvnp 4444"})

    report = verify_baseline("range-001", lifecycle=FakeLifecycle(), manifest_path=manifest)

    [failure] = failed_checks(report)
    assert failure["check"] == "process"
    assert failure["name"] == "leftover-listener"
    assert failure["expect"] == "absent"
    assert "pid 99" in failure["detail"]
    assert not any(c["check"] == "stray_process" for c in failed_checks(report))


# ---- Artifacts


def test_scenario_artifacts_are_reported(tmp_path, monkeypatch):
    manifest = write_baseline(tmp_path, {"artifacts": ["/tmp/*", "/target-data/*"]})
    fake_inspection(monkeypatch, globs={"/tmp/*": ["/tmp/attack-log.txt"], "/target-data/*": []})

    report = verify_baseline("range-001", lifecycle=FakeLifecycle(), manifest_path=manifest)

    [failure] = failed_checks(report)
    assert failure["check"] == "artifact"
    assert failure["pattern"] == "/tmp/*"
    assert failure["detail"] == "/tmp/attack-log.txt"


# ---- In-place cleanup (task 1.6.4)


def test_an_already_clean_environment_has_nothing_to_clean(tmp_path, monkeypatch):
    """The cleanup is idempotent: nothing to do is a cleaned environment, not an error —
    and the final verification confirms it, not just the absence of actions (1.6.7/1.6.9)."""
    manifest = write_baseline(tmp_path, {"artifacts": ["/tmp/*"]})
    state = fake_cleaning(monkeypatch, globs={"/tmp/*": []})

    report = cleanup_range("range-001", lifecycle=FakeLifecycle(), manifest_path=manifest)

    assert report["status"] == "cleaned"
    assert report["verified"] is True
    assert report["verification"]["status"] == "clean"
    assert report["actions"] == {"passed": 0, "failed": 0}
    assert report["containers"][0]["actions"] == []
    assert report["message"] == "Nothing to clean: the environment already matches the baseline."
    assert state["killed"] == state["deleted"] == state["restored"] == []


def test_a_stray_process_is_killed_and_confirmed_gone(tmp_path, monkeypatch):
    manifest = write_baseline(tmp_path, {})
    state = fake_cleaning(monkeypatch, snapshot={123: "sleep 5000"})

    report = cleanup_range("range-001", lifecycle=FakeLifecycle(), manifest_path=manifest)

    assert report["status"] == "cleaned"
    assert report["containers"][0]["actions"] == [
        {"action": "kill_process", "status": "pass", "detail": None, "pid": 123, "command": "sleep 5000"}
    ]
    assert state["killed"] == [123]


def test_an_expected_absent_process_found_running_is_killed_and_named(tmp_path, monkeypatch):
    """It dies like a stray, but the action carries the declaration's name, like the check does."""
    manifest = write_baseline(
        tmp_path,
        {"processes": [{"name": "leftover-listener", "command": "nc -lvnp 4444", "expect": "absent"}]},
    )
    state = fake_cleaning(monkeypatch, snapshot={99: "nc -lvnp 4444 "})

    report = cleanup_range("range-001", lifecycle=FakeLifecycle(), manifest_path=manifest)

    [action] = report["containers"][0]["actions"]
    assert action == {
        "action": "kill_process", "status": "pass", "detail": None,
        "pid": 99, "command": "nc -lvnp 4444", "name": "leftover-listener",
    }
    assert state["killed"] == [99]


def test_a_declared_running_process_is_left_running(tmp_path, monkeypatch):
    manifest = write_baseline(
        tmp_path,
        {"processes": [{"name": "target-agent", "command": "python3 /opt/agent.py"}]},
    )
    state = fake_cleaning(monkeypatch, snapshot={80: "python3 /opt/agent.py "})

    report = cleanup_range("range-001", lifecycle=FakeLifecycle(), manifest_path=manifest)

    assert report["containers"][0]["actions"] == []
    assert state["killed"] == []


def test_scenario_artifacts_are_deleted(tmp_path, monkeypatch):
    manifest = write_baseline(tmp_path, {"artifacts": ["/tmp/*", "/target-data/*"]})
    state = fake_cleaning(
        monkeypatch, globs={"/tmp/*": ["/tmp/attack-log.txt"], "/target-data/*": []}
    )

    report = cleanup_range("range-001", lifecycle=FakeLifecycle(), manifest_path=manifest)

    assert report["status"] == "cleaned"
    assert report["containers"][0]["actions"] == [
        {"action": "delete_artifact", "status": "pass", "detail": None,
         "path": "/tmp/attack-log.txt", "pattern": "/tmp/*"}
    ]
    assert state["deleted"] == ["/tmp/attack-log.txt"]


def test_a_modified_file_is_restored_from_the_baseline_copy(tmp_path, monkeypatch):
    manifest = write_baseline(
        tmp_path,
        {"files": [{"source": "files/etc/target.conf", "target": "/etc/target.conf"}]},
        files={"files/etc/target.conf": "original\n"},
    )
    state = fake_cleaning(monkeypatch, digests={"/etc/target.conf": sha256("tampered\n")})

    report = cleanup_range("range-001", lifecycle=FakeLifecycle(), manifest_path=manifest)

    assert report["status"] == "cleaned"
    [action] = report["containers"][0]["actions"]
    assert action["action"] == "restore_file"
    assert action["status"] == "pass"
    assert action["target"] == "/etc/target.conf"
    assert state["restored"] == [(TARGET, "/etc/target.conf")]


def test_a_missing_managed_file_is_restored(tmp_path, monkeypatch):
    manifest = write_baseline(
        tmp_path,
        {"files": [{"source": "files/etc/target.conf", "target": "/etc/target.conf"}]},
        files={"files/etc/target.conf": "original\n"},
    )
    state = fake_cleaning(monkeypatch)  # no digest for the target: the file is not there

    report = cleanup_range("range-001", lifecycle=FakeLifecycle(), manifest_path=manifest)

    [action] = report["containers"][0]["actions"]
    assert action["action"] == "restore_file"
    assert action["status"] == "pass"


def test_a_file_changed_only_in_owner_or_mode_is_restored(tmp_path, monkeypatch):
    content = "config\n"
    manifest = write_baseline(
        tmp_path,
        {"files": [{"source": "files/a.conf", "target": "/etc/a.conf", "owner": "root:root", "mode": "0644"}]},
        files={"files/a.conf": content},
    )
    state = fake_cleaning(
        monkeypatch,
        digests={"/etc/a.conf": sha256(content)},
        owner_modes={"/etc/a.conf": ("nobody:nogroup", "777")},
    )

    report = cleanup_range("range-001", lifecycle=FakeLifecycle(), manifest_path=manifest)

    [action] = report["containers"][0]["actions"]
    assert action["action"] == "restore_file"
    assert action["status"] == "pass"
    assert state["restored"] == [(TARGET, "/etc/a.conf")]


def test_a_declared_mode_matches_how_stat_prints_it(tmp_path, monkeypatch):
    """stat says 644 for a file the manifest declares as 0644: that file is in place, nothing to restore."""
    content = "config\n"
    manifest = write_baseline(
        tmp_path,
        {"files": [{"source": "files/a.conf", "target": "/etc/a.conf", "owner": "root:root", "mode": "0644"}]},
        files={"files/a.conf": content},
    )
    state = fake_cleaning(
        monkeypatch,
        digests={"/etc/a.conf": sha256(content)},
        owner_modes={"/etc/a.conf": ("root:root", "644")},
    )

    report = cleanup_range("range-001", lifecycle=FakeLifecycle(), manifest_path=manifest)

    assert report["containers"][0]["actions"] == []
    assert state["restored"] == []
    assert report["verified"] is True


def test_a_modified_profile_config_copy_is_restored(tmp_path, monkeypatch):
    """The lifecycle copies the config in, so a scenario can change it; the cleanup copies it back."""
    manifest = write_baseline(tmp_path, {})
    state = fake_cleaning(monkeypatch, digests={"/etc/ocmer/config/target.conf": sha256("profile=lab\n")})

    report = cleanup_range("range-001", lifecycle=FakeLifecycle(), manifest_path=manifest)

    [action] = report["containers"][0]["actions"]
    assert action["action"] == "restore_file"
    assert action["target"] == "/etc/ocmer/config/target.conf"
    assert state["restored"] == [(TARGET, "/etc/ocmer/config/target.conf")]


def test_every_container_is_cleaned(tmp_path, monkeypatch):
    manifest = write_baseline(tmp_path, {})
    fake_cleaning(monkeypatch, snapshot={123: "sleep 5000"})
    lifecycle = FakeLifecycle(containers=(TARGET, "ocmer-range-001-linux-target-2"))

    report = cleanup_range("range-001", lifecycle=lifecycle, manifest_path=manifest)

    assert [c["status"] for c in report["containers"]] == ["cleaned", "cleaned"]
    assert report["actions"] == {"passed": 2, "failed": 0}
    assert report["message"] == "2 action(s) done in place; verified clean — the targets keep running."


# ---- A range's tool container (2.6.2) isn't a target


TOOL = "ocmer-range-001-tool-1"


class WithToolContainer(FakeLifecycle):
    """status() as the lifecycle reports a range with a tool container: each container has a role."""

    def status(self, range_id):
        report = super().status(range_id)
        report["containers"] = [
            {**entry, "role": "tool" if entry["name"] == TOOL else "target"} for entry in report["containers"]
        ]
        return report


def test_the_tool_container_is_not_checked_against_the_target_baseline(tmp_path, monkeypatch):
    manifest = write_baseline(tmp_path, {"files": [], "processes": [], "artifacts": []})
    fake_inspection(monkeypatch)
    inspected = []
    monkeypatch.setattr(janitor, "_process_snapshot", lambda container: inspected.append(container) or {})

    report = verify_baseline("range-001", lifecycle=WithToolContainer(containers=(TARGET, TOOL)), manifest_path=manifest)

    assert report["status"] == "clean"
    assert [c["container"] for c in report["containers"]] == [TARGET]
    assert inspected == [TARGET]


def test_the_tool_container_is_not_cleaned_or_required_to_run(tmp_path, monkeypatch):
    manifest = write_baseline(tmp_path, {})
    state = fake_cleaning(monkeypatch, snapshot={123: "sleep 5000"})
    lifecycle = WithToolContainer(containers=(TARGET, TOOL))
    real_status = lifecycle.status

    def tool_stopped(range_id):
        report = real_status(range_id)
        for entry in report["containers"]:
            if entry["name"] == TOOL:
                entry["status"] = "stopped"
        return report

    lifecycle.status = tool_stopped

    report = cleanup_range("range-001", lifecycle=lifecycle, manifest_path=manifest)

    assert [c["container"] for c in report["containers"]] == [TARGET]
    assert report["actions"] == {"passed": 1, "failed": 0}
    assert state["events"] == [("kill", TARGET)]


def test_a_process_that_survives_the_kill_fails_the_cleanup(tmp_path, monkeypatch):
    manifest = write_baseline(tmp_path, {})
    state = fake_cleaning(monkeypatch, snapshot={123: "sleep 5000"}, apply=False)

    report = cleanup_range("range-001", lifecycle=FakeLifecycle(), manifest_path=manifest)

    assert report["status"] == "failed"
    assert report["actions"] == {"passed": 0, "failed": 1}
    assert report["message"] == "1 action(s) failed; see containers[].actions."
    [action] = failed_actions(report)
    assert action["pid"] == 123
    assert action["detail"] == "still running after the kill"
    assert state["killed"] == [123]  # it was asked; the confirmation is what failed


def test_an_artifact_that_survives_deletion_fails_the_cleanup(tmp_path, monkeypatch):
    manifest = write_baseline(tmp_path, {"artifacts": ["/tmp/*"]})
    fake_cleaning(monkeypatch, globs={"/tmp/*": ["/tmp/attack-log.txt"]}, apply=False)

    report = cleanup_range("range-001", lifecycle=FakeLifecycle(), manifest_path=manifest)

    [action] = failed_actions(report)
    assert action["path"] == "/tmp/attack-log.txt"
    assert action["detail"] == "still present after the deletion"


def test_a_file_that_still_differs_after_restoring_fails_the_cleanup(tmp_path, monkeypatch):
    manifest = write_baseline(
        tmp_path,
        {"files": [{"source": "files/etc/target.conf", "target": "/etc/target.conf"}]},
        files={"files/etc/target.conf": "original\n"},
    )
    fake_cleaning(monkeypatch, digests={"/etc/target.conf": sha256("tampered\n")}, apply=False)

    report = cleanup_range("range-001", lifecycle=FakeLifecycle(), manifest_path=manifest)

    [action] = failed_actions(report)
    assert action["target"] == "/etc/target.conf"
    assert action["detail"] == "content still differs from the copy on the host"


def test_a_range_that_is_not_running_cannot_be_cleaned(tmp_path):
    class StoppedLifecycle(FakeLifecycle):
        def status(self, range_id):
            report = super().status(range_id)
            report["containers"] = [{"name": TARGET, "status": "exited"}]
            return report

    with pytest.raises(RangeOperationError, match="start the range first"):
        cleanup_range("range-001", lifecycle=StoppedLifecycle(), manifest_path=tmp_path / "manifest.json")


def test_a_missing_declared_process_is_started(tmp_path, monkeypatch):
    """Task 1.6.6: required services/processes are restored — targets have no systemd, so the
    baseline's services are the processes it starts directly."""
    manifest = write_baseline(
        tmp_path,
        {"processes": [{"name": "target-agent", "command": "python3 /opt/agent.py"}]},
    )
    state = fake_cleaning(monkeypatch)  # nothing running: the agent is missing

    report = cleanup_range("range-001", lifecycle=FakeLifecycle(), manifest_path=manifest)

    assert report["status"] == "cleaned"
    assert report["containers"][0]["actions"] == [
        {"action": "start_process", "status": "pass", "detail": None,
         "name": "target-agent", "command": "python3 /opt/agent.py"}
    ]
    assert state["started"] == [(TARGET, "python3 /opt/agent.py")]


def test_a_running_declared_process_is_not_started_again(tmp_path, monkeypatch):
    """Running ones are left alone — no restart, no duplicate."""
    manifest = write_baseline(
        tmp_path,
        {"processes": [{"name": "target-agent", "command": "python3 /opt/agent.py"}]},
    )
    state = fake_cleaning(monkeypatch, snapshot={80: "python3 /opt/agent.py "})

    report = cleanup_range("range-001", lifecycle=FakeLifecycle(), manifest_path=manifest)

    assert report["containers"][0]["actions"] == []
    assert state["started"] == []


def test_processes_are_started_after_files_are_restored(tmp_path, monkeypatch):
    """The pipeline order: a restarted process finds its configuration back in place."""
    manifest = write_baseline(
        tmp_path,
        {
            "files": [{"source": "files/etc/agent.conf", "target": "/etc/agent.conf"}],
            "processes": [{"name": "target-agent", "command": "python3 /opt/agent.py"}],
        },
        files={"files/etc/agent.conf": "agent config\n"},
    )
    state = fake_cleaning(monkeypatch, digests={"/etc/agent.conf": sha256("tampered\n")})

    cleanup_range("range-001", lifecycle=FakeLifecycle(), manifest_path=manifest)

    kinds = [event[0] for event in state["events"]]
    assert kinds.index("restore") < kinds.index("start")


def test_a_process_that_wont_stay_running_fails_the_cleanup(tmp_path, monkeypatch):
    """A command that exits at once can't be restored in place; the report says so honestly."""
    manifest = write_baseline(
        tmp_path,
        {"processes": [{"name": "flaky-agent", "command": "python3 /opt/flaky.py"}]},
    )
    state = fake_cleaning(monkeypatch, apply=False)

    report = cleanup_range("range-001", lifecycle=FakeLifecycle(), manifest_path=manifest)

    assert report["status"] == "failed"
    [action] = failed_actions(report)
    assert action == {
        "action": "start_process", "status": "fail",
        "detail": "still not running after starting it",
        "name": "flaky-agent", "command": "python3 /opt/flaky.py",
    }
    assert state["started"] == [(TARGET, "python3 /opt/flaky.py")]  # it was asked; the confirmation failed


# ---- When Docker refuses a step, or a target goes away during the cleanup


class StopsAfterTheFirstLook(FakeLifecycle):
    """status() sees every target running once; after that they're stopped, as by a kill."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.looks = 0

    def status(self, range_id):
        report = super().status(range_id)
        self.looks += 1
        if self.looks > 1:
            report["containers"] = [{"name": name, "status": "exited"} for name in self.containers]
        return report


def kill_line(container=TARGET, pid=36, command="sleep 5000"):
    return (
        f"range_id=range-001 op=janitor event=action container={container} "
        f"action=kill_process status=pass pid={pid} command={command}"
    )


def test_a_step_docker_refuses_on_a_running_target_is_a_failed_action(tmp_path, monkeypatch):
    """Docker's own reason becomes the action's detail and the other steps still run, so the
    report offers the retry and the 1.3 reset instead of "can't be made"."""
    manifest = write_baseline(tmp_path, {"artifacts": ["/tmp/*"]})
    state = fake_cleaning(
        monkeypatch,
        snapshot={36: "sleep 5000"},
        globs={"/tmp/*": ["/tmp/attack-log.txt"]},
        digests={"/etc/ocmer/config/target.conf": sha256("profile=lab\n")},
        refuse={"restore": REFUSED},
    )

    report = cleanup_range("range-001", lifecycle=FakeLifecycle(), manifest_path=manifest)

    assert report["status"] == "failed"
    [failure] = failed_actions(report)
    assert failure["action"] == "restore_file"
    assert failure["target"] == "/etc/ocmer/config/target.conf"
    assert failure["detail"] == REFUSED
    assert state["killed"] == [36]
    assert state["deleted"] == ["/tmp/attack-log.txt"]
    assert report["verified"] is False  # the config copy still differs


def test_a_step_refused_because_the_target_stopped_ends_the_cleanup(tmp_path, monkeypatch, caplog):
    """Docker refusing a step on a target that no longer runs isn't a failed action: the cleanup
    can't go on. What it did first is on the trail, then the failure and the phase."""
    manifest = write_baseline(tmp_path, {"artifacts": ["/tmp/*"]})
    stopped = f"Error response from daemon: container {TARGET} is not running"
    fake_cleaning(
        monkeypatch,
        snapshot={36: "sleep 5000"},
        globs={"/tmp/*": ["/tmp/attack-log.txt"]},
        refuse={"delete": stopped},
    )

    with caplog.at_level(logging.INFO, logger="ocmer.janitor"):
        with pytest.raises(RangeOperationError, match="is not running"):
            cleanup_range("range-001", lifecycle=StopsAfterTheFirstLook(), manifest_path=manifest)

    trail = caplog.messages
    assert kill_line() in trail
    assert trail[-1].startswith(
        f"range_id=range-001 op=janitor event=failed phase=clean error=cannot clean container {TARGET}: {stopped}"
    )


def test_actions_are_on_the_trail_when_a_later_target_cant_be_cleaned(tmp_path, monkeypatch, caplog):
    """Each action is logged as it's made, so when the second target goes away (as in a kill), the
    first target's kill is still on the trail, before the failure."""
    manifest = write_baseline(tmp_path, {})
    fake_cleaning(monkeypatch, snapshot={36: "sleep 5000"})
    snapshot = janitor._process_snapshot

    def second_target_gone(container):
        if container == SECOND:
            raise RangeOperationError(
                f"cannot check container {SECOND}: Error response from daemon: No such container: {SECOND}"
            )
        return snapshot(container)

    monkeypatch.setattr(janitor, "_process_snapshot", second_target_gone)

    with caplog.at_level(logging.INFO, logger="ocmer.janitor"):
        with pytest.raises(RangeOperationError, match="No such container") as stopped:
            cleanup_range("range-001", lifecycle=FakeLifecycle(containers=(TARGET, SECOND)), manifest_path=manifest)

    assert stopped.value.cleanup_phase == "clean"
    trail = caplog.messages
    assert trail.index(kill_line()) < len(trail) - 1
    assert trail[-1].startswith(
        f"range_id=range-001 op=janitor event=failed phase=clean error=cannot check container {SECOND}"
    )


def test_a_target_lost_during_the_final_check_is_logged_as_failed(tmp_path, monkeypatch, caplog):
    manifest = write_baseline(tmp_path, {})
    fake_cleaning(monkeypatch, snapshot={36: "sleep 5000"})

    def gone(container):
        raise RangeOperationError(
            f"cannot check container {container}: Error response from daemon: No such container: {container}"
        )

    monkeypatch.setattr(janitor, "_filesystem_changes", gone)  # only the final check reads docker diff

    with caplog.at_level(logging.INFO, logger="ocmer.janitor"):
        with pytest.raises(RangeOperationError, match="No such container") as stopped:
            cleanup_range("range-001", lifecycle=FakeLifecycle(), manifest_path=manifest)

    assert stopped.value.cleanup_phase == "verify"
    trail = caplog.messages
    assert kill_line() in trail
    assert trail[-1].startswith(
        f"range_id=range-001 op=janitor event=failed phase=verify error=cannot check container {TARGET}"
    )


# ---- A run's environment is only cleaned once its run has ended


@pytest.mark.parametrize("status", ["pending", "running"])
def test_a_runs_environment_isnt_cleaned_while_the_run_is_going(tmp_path, monkeypatch, caplog, status):
    """The cleanup would kill the run's steps, so it refuses before touching anything."""
    manifest = write_baseline(tmp_path, {})
    state = fake_cleaning(monkeypatch, snapshot={36: "sleep 5000"})
    asked = []

    def run_status(run_key):
        asked.append(run_key)
        return status

    with caplog.at_level(logging.INFO, logger="ocmer.janitor"):
        with pytest.raises(RunStillActiveError, match=f"run '{RUN}' is still {status}") as refused:
            cleanup_range(RUN, lifecycle=FakeLifecycle(), manifest_path=manifest, run_status=run_status)

    assert refused.value.cleanup_phase is None  # refused before anything was touched
    assert asked == [RUN]
    assert state["killed"] == state["deleted"] == state["restored"] == state["started"] == []
    assert caplog.messages[-1].startswith(
        f"range_id={RUN} op=janitor event=failed error=run '{RUN}' is still {status}"
    )


@pytest.mark.parametrize("status", ["passed", "failed", "killed", "error", None])
def test_a_runs_environment_is_cleaned_once_the_run_has_ended(tmp_path, monkeypatch, status):
    """None: no run has the ID, as for an environment create_run_environment.py made."""
    manifest = write_baseline(tmp_path, {})
    state = fake_cleaning(monkeypatch, snapshot={36: "sleep 5000"})

    report = cleanup_range(
        RUN, lifecycle=FakeLifecycle(), manifest_path=manifest, run_status=lambda run_key: status
    )

    assert report["status"] == "cleaned"
    assert state["killed"] == [36]


def test_a_run_isnt_cleaned_when_its_status_cant_be_read(tmp_path, monkeypatch):
    """Not knowing isn't taken as "the run has ended"."""
    manifest = write_baseline(tmp_path, {})
    state = fake_cleaning(monkeypatch, snapshot={36: "sleep 5000"})

    def unreachable(run_key):
        raise psycopg.OperationalError(
            'connection failed: connection to server at "127.0.0.1", port 5432 failed: Connection refused'
        )

    with pytest.raises(RangeOperationError, match=f"cannot tell whether run '{RUN}' is still going"):
        cleanup_range(RUN, lifecycle=FakeLifecycle(), manifest_path=manifest, run_status=unreachable)
    assert state["killed"] == []


def test_ranges_made_by_hand_are_never_looked_up(tmp_path, monkeypatch):
    manifest = write_baseline(tmp_path, {})
    fake_cleaning(monkeypatch)

    def must_not_be_asked(run_key):
        raise AssertionError(f"looked up {run_key}")

    report = cleanup_range(
        "range-001", lifecycle=FakeLifecycle(), manifest_path=manifest, run_status=must_not_be_asked
    )

    assert report["status"] == "cleaned"


def test_checking_a_runs_target_doesnt_look_the_run_up(monkeypatch):
    """verify_baseline only reads, so it may look at a run's target while the run goes on."""
    fake_inspection(monkeypatch)

    def must_not_be_asked(run_key):
        raise AssertionError(f"looked up {run_key}")

    monkeypatch.setattr(janitor, "_run_status_from_database", must_not_be_asked)

    assert verify_baseline(RUN, lifecycle=FakeLifecycle())["status"] == "clean"


def test_a_pending_run_is_found_in_the_database(empty_database_url, example_data, tmp_path, monkeypatch):
    """By default the run's status comes from the database the backend uses."""
    prepare_database(empty_database_url)
    with psycopg.connect(empty_database_url) as conn:
        save_scenario(conn, example_data, approval_status="pending_approval")
        decide_plan(conn, example_data["scenario_id"], "approved", "operator", "Approved")
        create_run_for_scenario(conn, example_data, run_key=RUN)
    monkeypatch.setattr(settings, "database_url", empty_database_url)
    manifest = write_baseline(tmp_path, {})
    state = fake_cleaning(monkeypatch, snapshot={36: "sleep 5000"})

    with pytest.raises(RunStillActiveError, match="is still pending"):
        cleanup_range(RUN, lifecycle=FakeLifecycle(), manifest_path=manifest)
    assert state["killed"] == []

    no_run = "run-20261121-120000-000002"  # no run has this ID: an environment made without one
    assert cleanup_range(no_run, lifecycle=FakeLifecycle(), manifest_path=manifest)["status"] == "cleaned"


def test_a_database_that_cant_be_reached_refuses_a_run(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "database_url", "postgresql://postgres@127.0.0.1:1/ocmer")
    monkeypatch.setattr(settings, "database_connect_timeout_seconds", 1)
    manifest = write_baseline(tmp_path, {})
    state = fake_cleaning(monkeypatch, snapshot={36: "sleep 5000"})

    with pytest.raises(RangeOperationError, match="cannot tell whether run"):
        cleanup_range(RUN, lifecycle=FakeLifecycle(), manifest_path=manifest)
    assert state["killed"] == []


# ---- Verification as the cleanup's final phase (task 1.6.7)


def test_a_cleaned_environment_is_verified_in_the_same_report(tmp_path, monkeypatch):
    """The janitor reports whether the cleanup succeeded: the same read-only checks as
    verify_baseline, re-run on the cleaned targets, rather than the actions' own
    confirmations."""
    manifest = write_baseline(
        tmp_path,
        {
            "files": [{"source": "files/etc/demo.conf", "target": "/etc/demo.conf",
                       "owner": "root:root", "mode": "0644"}],
            "processes": [{"name": "demo-agent", "command": "sleep 3000"}],
        },
        files={"files/etc/demo.conf": "demo baseline content\n"},
    )
    fake_cleaning(
        monkeypatch,
        snapshot={36: "sleep 5000"},
        digests={"/etc/demo.conf": sha256("tampered\n")},
        owner_modes={"/etc/demo.conf": ("root:root", "600")},
        globs={"/tmp/*": ["/tmp/attack-log.txt"]},
    )

    report = cleanup_range("range-001", lifecycle=FakeLifecycle(), manifest_path=manifest)

    assert report["status"] == "cleaned"
    assert report["verified"] is True
    assert report["verification"]["status"] == "clean"
    assert report["verification"]["containers"][0]["status"] == "clean"
    assert report["verification"]["checks"]["failed"] == 0
    assert "verified clean" in report["message"]


def test_residue_outside_the_manifests_surface_leaves_the_cleanup_unverified(tmp_path, monkeypatch):
    """What the cleanup can't touch is named by the final verification: the actions all
    pass, but the report doesn't claim the environment matches the baseline."""
    manifest = write_baseline(tmp_path, {})
    fake_cleaning(monkeypatch, changes=[("added", "/root/backdoor")])  # as _filesystem_changes words it

    report = cleanup_range("range-001", lifecycle=FakeLifecycle(), manifest_path=manifest)

    assert report["status"] == "cleaned"  # nothing failed — there was nothing to do
    assert report["actions"] == {"passed": 0, "failed": 0}
    assert report["verified"] is False
    assert report["verification"]["status"] == "dirty"
    [failure] = [
        check for check in report["verification"]["containers"][0]["checks"]
        if check["status"] == "fail"
    ]
    assert failure["check"] == "filesystem"
    assert failure["changes"] == [{"path": "/root/backdoor", "change": "added"}]
    assert "still fail after the cleanup" in report["message"]


def test_a_failed_action_leaves_the_cleanup_unverified(tmp_path, monkeypatch):
    manifest = write_baseline(
        tmp_path, {"processes": [{"name": "flaky-agent", "command": "python3 /opt/flaky.py"}]},
    )
    fake_cleaning(monkeypatch, apply=False)

    report = cleanup_range("range-001", lifecycle=FakeLifecycle(), manifest_path=manifest)

    assert report["status"] == "failed"
    assert report["verified"] is False
    assert report["verification"]["status"] == "dirty"


def test_the_cleanup_verifies_with_the_same_checks_as_verify_baseline(tmp_path, monkeypatch):
    """The final phase is verify_baseline's own check machinery, not a second definition
    of clean: given the same state, both report the same containers."""
    manifest = write_baseline(
        tmp_path, {"processes": [{"name": "demo-agent", "command": "sleep 3000"}]},
    )
    fake_cleaning(monkeypatch)  # the agent isn't running: dirty before, started by the cleanup

    cleaned = cleanup_range("range-001", lifecycle=FakeLifecycle(), manifest_path=manifest)
    checked = verify_baseline("range-001", lifecycle=FakeLifecycle(), manifest_path=manifest)

    assert cleaned["verified"] is True
    assert cleaned["verification"]["containers"] == checked["containers"]


# ---- The janitor's log trail (task 1.6.8)


def test_every_cleanup_action_and_outcome_goes_on_the_trail(tmp_path, monkeypatch, caplog):
    manifest = write_baseline(
        tmp_path,
        {
            "files": [{"source": "files/etc/demo.conf", "target": "/etc/demo.conf"}],
            "processes": [{"name": "demo-agent", "command": "sleep 3000"}],
        },
        files={"files/etc/demo.conf": "demo\n"},
    )
    fake_cleaning(monkeypatch, snapshot={36: "sleep 5000"}, digests={"/etc/demo.conf": sha256("tampered\n")})

    with caplog.at_level(logging.INFO, logger="ocmer.janitor"):
        report = cleanup_range("range-001", lifecycle=FakeLifecycle(), manifest_path=manifest)

    assert report["verified"] is True
    trail = caplog.messages
    assert "range_id=range-001 op=janitor event=begin" in trail
    assert (
        f"range_id=range-001 op=janitor event=action container={TARGET} "
        "action=kill_process status=pass pid=36 command=sleep 5000" in trail
    )
    assert any(
        line.startswith(
            f"range_id=range-001 op=janitor event=action container={TARGET} "
            "action=restore_file status=pass target=/etc/demo.conf"
        )
        for line in trail
    )  # the source= field follows, with the test's tmp path in it
    assert (
        f"range_id=range-001 op=janitor event=action container={TARGET} "
        "action=start_process status=pass name=demo-agent command=sleep 3000" in trail
    )
    assert any(
        "op=janitor event=success phase=verify status=clean" in line and "failed=0" in line
        for line in trail
    )
    assert "range_id=range-001 op=janitor event=success status=cleaned verified=true actions=3" in trail


def test_failed_actions_and_a_failed_cleanup_are_logged(tmp_path, monkeypatch, caplog):
    """A failed action is a warning naming what couldn't be fixed; a cleanup that couldn't
    fully restore is an error entry, like the lifecycle's own failures."""
    manifest = write_baseline(
        tmp_path, {"processes": [{"name": "flaky-agent", "command": "python3 /opt/flaky.py"}]},
    )
    fake_cleaning(monkeypatch, apply=False)

    with caplog.at_level(logging.INFO, logger="ocmer.janitor"):
        report = cleanup_range("range-001", lifecycle=FakeLifecycle(), manifest_path=manifest)

    assert report["status"] == "failed"
    assert report["verified"] is False
    warnings = [record.message for record in caplog.records if record.levelno == logging.WARNING]
    assert warnings == [
        f"range_id=range-001 op=janitor event=action container={TARGET} "
        "action=start_process status=fail detail=still not running after starting it "
        "name=flaky-agent command=python3 /opt/flaky.py",
        # The final check still failing is named too, not just counted.
        f"range_id=range-001 op=janitor event=check phase=verify container={TARGET} "
        "check=process status=fail detail='python3 /opt/flaky.py' is not running "
        "name=flaky-agent expect=running",
    ]
    [error] = [record for record in caplog.records if record.levelno == logging.ERROR]
    assert error.message == (
        "range_id=range-001 op=janitor event=failed status=failed verified=false "
        "actions=0 failed_actions=1 failed_checks=1"
    )


def test_verification_logs_its_result(monkeypatch, caplog):
    fake_inspection(monkeypatch)
    with caplog.at_level(logging.INFO, logger="ocmer.janitor"):
        verify_baseline("range-001", lifecycle=FakeLifecycle())
    [begin, result] = [line for line in caplog.messages if "op=verify" in line]
    assert begin == "range_id=range-001 op=verify event=begin"
    assert result.startswith("range_id=range-001 op=verify event=success status=clean")
    assert "failed=0" in result

    fake_inspection(monkeypatch, snapshot={36: "sleep 5000"})
    with caplog.at_level(logging.INFO, logger="ocmer.janitor"):
        report = verify_baseline("range-001", lifecycle=FakeLifecycle())
    assert report["status"] == "dirty"
    [result] = [line for line in caplog.messages if "op=verify event=success status=dirty" in line]
    assert "failed=1" in result


def test_failed_checks_are_named_on_the_trail(monkeypatch, caplog):
    """The trail says which checks failed, as the report does, before the counts."""
    fake_inspection(monkeypatch, snapshot={36: "sleep 5000"}, changes=[("added", "/root/backdoor")])

    with caplog.at_level(logging.INFO, logger="ocmer.janitor"):
        verify_baseline("range-001", lifecycle=FakeLifecycle())

    warnings = [record.message for record in caplog.records if record.levelno == logging.WARNING]
    assert warnings == [
        f"range_id=range-001 op=verify event=check container={TARGET} "
        "check=stray_process status=fail pid=36 command=sleep 5000",
        f"range_id=range-001 op=verify event=check container={TARGET} "
        "check=filesystem status=fail detail=/root/backdoor (added)",
    ]
    assert caplog.messages[-1].startswith("range_id=range-001 op=verify event=success status=dirty")


def test_a_cleanup_that_cant_be_made_logs_the_failure(monkeypatch, caplog):
    class Missing(FakeLifecycle):
        def status(self, range_id):
            raise RangeNotFoundError(f"range {range_id!r} is not registered")

    with caplog.at_level(logging.INFO, logger="ocmer.janitor"):
        with pytest.raises(RangeNotFoundError):
            cleanup_range("range-404", lifecycle=Missing())

    trail = [line for line in caplog.messages if "op=janitor" in line]
    assert trail[0] == "range_id=range-404 op=janitor event=begin"
    assert trail[-1].startswith("range_id=range-404 op=janitor event=failed error=")


# ---- Janitor logging setup (task 1.6.8)


@pytest.fixture
def clean_janitor_logger():
    """Hand the test the janitor's and the lifecycle's loggers without handlers, then put them back.

    Both are shared by the whole test run, so a test that sets them up starts from what a fresh
    process has, and leaves them as it found them (propagation included, which caplog needs).
    """
    saved = []
    for shared in (janitor.logger, range_lifecycle.logger):
        saved.append((shared, shared.level, shared.propagate, list(shared.handlers)))
        for handler in list(shared.handlers):
            shared.removeHandler(handler)
    yield
    for shared, level, propagate, handlers in saved:
        for handler in list(shared.handlers):
            shared.removeHandler(handler)
            handler.close()
        for handler in handlers:
            shared.addHandler(handler)
        shared.setLevel(level)
        shared.propagate = propagate


def test_the_lifecycle_and_the_janitor_share_one_trail_file(clean_janitor_logger, monkeypatch, tmp_path):
    """Each logger gets one file handler on <OCMER_DATA_DIR>/lifecycle.log and stops propagating, so
    the run pipeline's and kill switch's lifecycle records and the janitor's land in one history,
    once each."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    trail = tmp_path / "lifecycle.log"

    assert range_lifecycle.setup_lifecycle_logging() == trail
    assert janitor.setup_janitor_logging() == trail

    for shared in (range_lifecycle.logger, janitor.logger):
        assert shared.propagate is False
        [file_handler] = [handler for handler in shared.handlers if isinstance(handler, logging.FileHandler)]
        assert Path(file_handler.baseFilename) == trail
    range_lifecycle.logger.info("range_id=range-001 op=start event=success")
    janitor.logger.info("range_id=range-001 op=janitor event=begin")
    lines = trail.read_text(encoding="utf-8").splitlines()
    assert [line.split(" INFO ", 1)[1] for line in lines] == [
        "range_id=range-001 op=start event=success",
        "range_id=range-001 op=janitor event=begin",
    ]


@pytest.mark.parametrize("operation", ["verify", "cleanup"])
def test_without_a_lifecycle_the_trail_is_set_up_too(tmp_path, monkeypatch, operation):
    """Like kill_run and the run pipeline, the default path logs to lifecycle.log, so a caller such as
    a future API route doesn't lose the trail by forgetting to set it up."""
    set_up = []
    monkeypatch.setattr(janitor, "setup_lifecycle_logging", lambda: set_up.append("lifecycle"))
    monkeypatch.setattr(janitor, "setup_janitor_logging", lambda: set_up.append("janitor"))
    monkeypatch.setattr(range_lifecycle, "DockerComposeRangeLifecycle", FakeLifecycle)
    manifest = write_baseline(tmp_path, {})
    fake_cleaning(monkeypatch)

    run = verify_baseline if operation == "verify" else cleanup_range
    run("range-001", manifest_path=manifest)

    assert set_up == ["lifecycle", "janitor"]


def test_janitor_logging_appends_to_the_lifecycles_trail_file(clean_janitor_logger, monkeypatch, tmp_path):
    """One trail file for every range operation: the janitor's records land in the same
    data/lifecycle.log the lifecycle writes."""
    monkeypatch.setattr(janitor.settings, "data_dir", tmp_path)

    path = janitor.setup_janitor_logging()

    assert path == tmp_path / "lifecycle.log"
    janitor.logger.info("range_id=range-001 op=janitor event=begin")
    assert "op=janitor event=begin" in path.read_text(encoding="utf-8")


def test_janitor_logging_is_safe_to_set_up_twice(clean_janitor_logger, tmp_path):
    log = tmp_path / "janitor.log"

    assert janitor.setup_janitor_logging(log_file=log) == log
    assert janitor.setup_janitor_logging(log_file=log) == log

    janitor.logger.warning("once")
    assert log.read_text(encoding="utf-8").count("once") == 1  # one file handler, not two


def test_janitor_logging_tolerates_an_unopenable_file(clean_janitor_logger, tmp_path):
    blocked = tmp_path / "blocked"
    blocked.write_text("a file, not a directory")

    assert janitor.setup_janitor_logging(log_file=blocked / "lifecycle.log") is None
    # console logging still works
    janitor.logger.warning("to stderr")
    assert any(
        isinstance(handler, logging.StreamHandler) and not isinstance(handler, logging.FileHandler)
        for handler in janitor.logger.handlers
    )


# ---- Errors, not answers


def test_a_range_that_is_not_running_cannot_be_verified(tmp_path):
    class StoppedLifecycle(FakeLifecycle):
        def status(self, range_id):
            report = super().status(range_id)
            report["containers"] = [{"name": TARGET, "status": "exited"}]
            return report

    with pytest.raises(RangeOperationError, match="start the range first"):
        verify_baseline("range-001", lifecycle=StoppedLifecycle(), manifest_path=tmp_path / "manifest.json")


def test_a_range_without_containers_is_not_found():
    with pytest.raises(RangeNotFoundError):
        verify_baseline("range-001", lifecycle=FakeLifecycle(containers=()), manifest_path=None)


def test_a_range_with_no_recorded_profile_needs_an_explicit_baseline(tmp_path, monkeypatch):
    """With no profile there's no config to compare, so the copied config's paths aren't changes either."""
    fake_inspection(monkeypatch, changes=FRESH_DIFF)
    lifecycle = FakeLifecycle(profile="unknown")

    with pytest.raises(BaselineError, match="no recorded profile"):
        verify_baseline("range-001", lifecycle=lifecycle)

    manifest = write_baseline(tmp_path, {})
    report = verify_baseline("range-001", lifecycle=lifecycle, manifest_path=manifest)
    assert report["status"] == "clean"


def test_the_baseline_comes_from_the_ranges_profile(monkeypatch):
    """Without an override the manifest is the profile's committed one, and so is the config compared."""
    fake_inspection(monkeypatch, profile="lab")

    report = verify_baseline("range-001", lifecycle=FakeLifecycle(profile="lab"))

    assert report["profile"] == "lab"
    assert report["status"] == "clean"  # the committed lab baseline and lab's own config


@pytest.mark.parametrize(
    "manifest, files, problem",
    [
        ({"files": [{"source": "files/missing.conf", "target": "/etc/x"}]}, {}, "not found"),
        ({"files": [{"source": "../escape.conf", "target": "/etc/x"}]}, {"../escape.conf": "x"}, "escapes"),
        ({"files": [{"source": "f", "target": "etc/x"}]}, {"f": "x"}, "absolute"),
        ({"processes": [{"name": "x", "command": "x", "expect": "sometimes"}]}, {}, "expect"),
        ({"files": [{"source": "f", "target": "/etc/x", "mode": "rwx"}]}, {"f": "x"}, "mode"),
        ({"artifacts": ["tmp/*"]}, {}, "absolute"),
    ],
)
def test_an_invalid_manifest_is_a_baseline_error(tmp_path, manifest, files, problem):
    path = write_baseline(tmp_path, manifest, files=files)

    with pytest.raises(BaselineError, match=problem):
        load_baseline("baseline", path)


def test_an_unknown_profile_without_an_override_is_a_baseline_error():
    with pytest.raises(BaselineError, match="unknown profile"):
        load_baseline("staging")


# ---- Talking to Docker: the helpers themselves, against the shared FakeDocker


def test_a_target_that_stops_during_the_check_is_an_error_not_clean(tmp_path, docker):
    """docker exec exits 1 for a stopped target, as a failing command inside would; it isn't an answer."""
    manifest = write_baseline(tmp_path, {"artifacts": ["/tmp/*"]})
    docker.containers[TARGET] = "exited"  # status() saw it running; it stopped after that

    with pytest.raises(RangeOperationError, match="is not running"):
        verify_baseline("range-001", lifecycle=FakeLifecycle(), manifest_path=manifest)


def test_a_target_removed_during_the_check_is_an_error(tmp_path, docker):
    manifest = write_baseline(tmp_path, {})  # TARGET isn't in docker.containers: removed, as by a kill

    with pytest.raises(RangeOperationError, match="No such container"):
        verify_baseline("range-001", lifecycle=FakeLifecycle(), manifest_path=manifest)


def test_docker_failing_during_the_check_is_an_error(tmp_path, docker):
    manifest = write_baseline(tmp_path, {})
    docker.containers[TARGET] = "running"
    docker.fail = {"exec", "diff"}

    with pytest.raises(RangeOperationError, match=DAEMON_DOWN):
        verify_baseline("range-001", lifecycle=FakeLifecycle(), manifest_path=manifest)


def test_a_check_that_hangs_stops_at_the_quick_time_limit(docker):
    docker.containers[TARGET] = "running"
    docker.hang = {"exec"}

    with pytest.raises(RangeOperationError, match="timed out"):
        janitor._process_snapshot(TARGET)
    assert docker.limits("exec") == {DOCKER_TIMEOUT_SECONDS}


def test_the_process_snapshot_leaves_out_pid_1_and_its_own_shell(docker):
    """The script reports its own PID first; PID 1 and the snapshot shell drop out."""
    docker.containers[TARGET] = "running"
    docker.exec_output = "self 77\n1 S sleep infinity \n77 S sh -c echo self \n123 S sleep 5000 \n"

    assert janitor._process_snapshot(TARGET) == {123: "sleep 5000"}


def test_zombies_are_left_out_of_the_snapshot_by_their_state(docker):
    """What the cleanup killed stays a zombie, since sleep infinity never reaps it; it isn't running."""
    docker.containers[TARGET] = "running"
    docker.exec_output = "self 77\n88 Z \n89 Z sleep 5000 \n90 X \n123 S sleep 5000 \n"

    assert janitor._process_snapshot(TARGET) == {123: "sleep 5000"}


def test_a_live_process_without_a_command_line_is_still_listed(docker):
    """A blank command line doesn't make a process a zombie: it's listed, so it can be reported."""
    docker.containers[TARGET] = "running"
    docker.exec_output = "self 77\n91 S \n92 S    \n"

    assert janitor._process_snapshot(TARGET) == {91: janitor.NO_COMMAND_LINE, 92: janitor.NO_COMMAND_LINE}


def test_a_line_that_isnt_a_process_is_an_error(docker):
    """With line breaks turned into spaces each process is one line, so any other line means the
    answer isn't a snapshot, rather than a process that can be skipped."""
    docker.containers[TARGET] = "running"
    docker.exec_output = "self 77\n286 S \nhidden 9999 \n"

    with pytest.raises(RangeOperationError, match="unexpected answer 'hidden 9999'"):
        janitor._process_snapshot(TARGET)


def test_the_snapshot_keeps_each_process_on_one_line_and_reads_its_state(docker):
    """The state is read after the last ")" of /proc/<pid>/stat, so a process name holding ") Z"
    can't pass for a zombie, and NULs and line breaks in a command line become spaces."""
    docker.containers[TARGET] = "running"
    docker.exec_output = "self 77\n"

    janitor._process_snapshot(TARGET)

    [script] = [c[5] for c in docker.commands if c[1] == "exec"]
    assert 'stat=$(cat "$d/stat" 2>/dev/null) || continue; rest=${stat##*)}; rest=${rest# }; ' in script
    assert 'printf "%s %s " "${d#/proc/}" "${rest%% *}"; ' in script
    assert "tr '\\000\\n' '  ' < \"$d/cmdline\"" in script


def test_an_answer_that_isnt_a_process_listing_is_an_error(docker):
    """Without the snapshot's own PID first, an empty answer can't be told from "no processes"."""
    docker.containers[TARGET] = "running"
    docker.exec_output = ""

    with pytest.raises(RangeOperationError, match="unexpected answer"):
        janitor._process_snapshot(TARGET)


def test_a_file_digest_is_read_from_sha256sum(docker):
    docker.containers[TARGET] = "running"
    digest = sha256("x\n")

    docker.exec_output = f"{digest}  /etc/x\n"
    assert janitor._file_digest(TARGET, "/etc/x") == digest
    docker.exec_output = "missing\n"
    assert janitor._file_digest(TARGET, "/etc/x") is None
    docker.exec_output = ""
    with pytest.raises(RangeOperationError, match="unexpected answer"):
        janitor._file_digest(TARGET, "/etc/x")


def test_owner_and_mode_are_read_from_stat(docker):
    docker.containers[TARGET] = "running"

    docker.exec_output = "root:root 644\n"
    assert janitor._file_owner_mode(TARGET, "/etc/x") == ("root:root", "644")
    docker.exec_output = "missing\n"
    assert janitor._file_owner_mode(TARGET, "/etc/x") is None
    docker.exec_output = ""
    with pytest.raises(RangeOperationError, match="unexpected answer"):
        janitor._file_owner_mode(TARGET, "/etc/x")


def test_the_glob_lists_what_the_shell_found(docker):
    docker.containers[TARGET] = "running"

    docker.exec_output = "/tmp/attack-log.txt\n/tmp/b c\n"
    assert janitor._glob(TARGET, "/tmp/*") == ["/tmp/attack-log.txt", "/tmp/b c"]
    docker.exec_output = ""
    assert janitor._glob(TARGET, "/tmp/*") == []


def test_file_changes_are_read_from_docker_diff(docker):
    docker.containers[TARGET] = "running"
    docker.diffs[TARGET] = "C /etc\nA /etc/ocmer\nA /tmp/x\nD /usr/bin/ping\n"

    assert janitor._filesystem_changes(TARGET) == [
        ("changed", "/etc"),
        ("added", "/etc/ocmer"),
        ("added", "/tmp/x"),
        ("deleted", "/usr/bin/ping"),
    ]
    docker.fail = {"diff"}
    with pytest.raises(RangeOperationError, match=DAEMON_DOWN):
        janitor._filesystem_changes(TARGET)


def test_kills_are_one_sigkill_that_tolerates_gone_pids(docker):
    """One exec kills every PID; a PID that vanished mid-flight is gone all the same, not an error."""
    docker.containers[TARGET] = "running"

    janitor._kill_processes(TARGET, [36, 99])

    [cmd] = [c for c in docker.commands if c[1] == "exec"]
    assert cmd[:5] == ["docker", "exec", TARGET, "sh", "-c"]
    assert cmd[5] == "kill -9 36 99 2>/dev/null; true"


def test_artifacts_are_deleted_with_one_rm_rf(docker):
    docker.containers[TARGET] = "running"

    janitor._delete_paths(TARGET, ["/tmp/attack-log.txt", "/tmp/a b"])

    [cmd] = [c for c in docker.commands if c[1] == "exec"]
    assert cmd[5] == "rm -rf -- /tmp/attack-log.txt '/tmp/a b'"


def test_a_process_is_started_detached_with_output_discarded(docker):
    """One exec, backgrounded in a subshell: the exec returns at once and the process keeps
    running; output and stdin are redirected so nothing holds the exec's pipes open."""
    docker.containers[TARGET] = "running"

    janitor._start_process(TARGET, "python3 /opt/agent.py --port 8080")

    [cmd] = [c for c in docker.commands if c[1] == "exec"]
    assert cmd[5] == "(python3 /opt/agent.py --port 8080) >/dev/null 2>&1 </dev/null &"


def test_a_file_is_restored_with_docker_cp_and_the_declared_fixes(tmp_path, docker):
    docker.containers[TARGET] = "running"
    copy = tmp_path / "target.conf"
    copy.write_bytes(b"original\n")
    file = ManagedFile(
        source=copy, target="/etc/target.conf", owner="root:root", mode="0644", sha256="0" * 64
    )

    janitor._restore_file(TARGET, file)

    scripts = [c[5] for c in docker.commands if c[1] == "exec"]
    assert scripts == [
        "mkdir -p /etc && rm -rf /etc/target.conf",
        "chown root:root /etc/target.conf && chmod 0644 /etc/target.conf",
    ]
    [cp] = [c for c in docker.commands if c[1] == "cp"]
    assert cp == ["docker", "cp", str(copy), f"{TARGET}:/etc/target.conf"]


def test_a_file_without_declared_metadata_is_just_copied(tmp_path, docker):
    docker.containers[TARGET] = "running"
    copy = tmp_path / "target.conf"
    copy.write_bytes(b"original\n")
    file = ManagedFile(source=copy, target="/etc/target.conf", owner=None, mode=None, sha256="0" * 64)

    janitor._restore_file(TARGET, file)

    [script] = [c[5] for c in docker.commands if c[1] == "exec"]
    assert script == "mkdir -p /etc && rm -rf /etc/target.conf"


def test_a_restore_docker_refuses_carries_dockers_reason(tmp_path, docker):
    """mkdir failing inside a running target (the config folder replaced by a file) is the cleanup
    step being refused, worded as a cleanup, with Docker's own words kept for the action's detail."""
    docker.containers[TARGET] = "running"
    docker.exec_errors["mkdir -p"] = (1, REFUSED)
    copy = tmp_path / "target.conf"
    copy.write_bytes(b"profile=baseline\n")
    file = ManagedFile(source=copy, target="/etc/ocmer/config/target.conf", owner=None, mode=None, sha256="0" * 64)

    with pytest.raises(RangeOperationError, match=f"cannot clean container {TARGET}: mkdir") as refused:
        janitor._restore_file(TARGET, file)

    assert refused.value.reason == REFUSED
    assert not [c for c in docker.commands if c[1] == "cp"]  # nothing copied after the refusal


def test_a_cleanup_step_that_hangs_stops_at_the_quick_time_limit(docker):
    docker.containers[TARGET] = "running"
    docker.hang = {"exec"}

    with pytest.raises(RangeOperationError, match="timed out"):
        janitor._kill_processes(TARGET, [123])
    assert docker.limits("exec") == {DOCKER_TIMEOUT_SECONDS}


# ---- The script


def record_logging_set_up(monkeypatch, cli, trail=None):
    """Stand in for both logging setups in a script, noting which ran; the janitor's answers trail."""
    set_up = []
    monkeypatch.setattr(cli, "setup_lifecycle_logging", lambda: set_up.append("lifecycle"))
    monkeypatch.setattr(cli, "setup_janitor_logging", lambda: set_up.append("janitor") or trail)
    return set_up


@pytest.fixture
def script(monkeypatch):
    monkeypatch.setattr(verify_baseline_cli, "DockerComposeRangeLifecycle", FakeLifecycle)
    verify_baseline_cli.logging_set_up = record_logging_set_up(monkeypatch, verify_baseline_cli)
    return verify_baseline_cli


def run_script(monkeypatch, *args):
    monkeypatch.setattr(sys, "argv", ["verify_baseline.py", "range-001", *args])
    return verify_baseline_cli.main()


def test_the_script_exits_zero_on_a_clean_environment(tmp_path, monkeypatch, script, capsys):
    monkeypatch.setattr(
        script, "verify_baseline",
        lambda range_id, lifecycle=None, manifest_path=None: {"status": "clean", "message": "Environment matches the baseline."},
    )

    assert run_script(monkeypatch) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "clean"
    assert script.logging_set_up == ["lifecycle", "janitor"]  # both trails, before the check


def test_the_script_passes_the_manifest_on(monkeypatch, script):
    seen = {}

    def clean(range_id, lifecycle=None, manifest_path=None):
        seen.update(range_id=range_id, manifest_path=manifest_path)
        return {"status": "clean", "message": "Environment matches the baseline."}

    monkeypatch.setattr(script, "verify_baseline", clean)

    assert run_script(monkeypatch, "--manifest", "dev/manifest.json") == 0
    assert seen == {"range_id": "range-001", "manifest_path": "dev/manifest.json"}


def test_the_script_exits_one_on_a_dirty_environment_and_points_at_the_cleanup(monkeypatch, script, capsys):
    monkeypatch.setattr(
        script, "verify_baseline",
        lambda range_id, lifecycle=None, manifest_path=None: {"status": "dirty", "message": "1 check(s) failed; see containers[].checks."},
    )

    assert run_script(monkeypatch) == 1
    captured = capsys.readouterr()
    assert json.loads(captured.out)["status"] == "dirty"  # stdout stays the report alone
    assert "cleanup_range.py range-001" in captured.err


@pytest.mark.parametrize(
    "error",
    [
        BaselineError("bad manifest"),
        RangeOperationError(f"cannot check container {TARGET}: Error response from daemon: container is not running"),
    ],
)
def test_the_script_exits_two_when_the_check_cant_be_made(monkeypatch, script, capsys, error):
    """Not 1, which means dirty, so a script gating on it can tell the two apart."""

    def failing(range_id, lifecycle=None, manifest_path=None):
        raise error

    monkeypatch.setattr(script, "verify_baseline", failing)

    assert run_script(monkeypatch) == 2
    assert f"error: {error}" in capsys.readouterr().err


# ---- The cleanup script


@pytest.fixture
def cleanup_script(monkeypatch):
    monkeypatch.setattr(cleanup_range_cli, "DockerComposeRangeLifecycle", FakeLifecycle)
    cleanup_range_cli.logging_set_up = record_logging_set_up(monkeypatch, cleanup_range_cli)
    return cleanup_range_cli


def run_cleanup_script(monkeypatch, *args):
    monkeypatch.setattr(sys, "argv", ["cleanup_range.py", "range-001", *args])
    return cleanup_range_cli.main()


def test_the_cleanup_script_exits_zero_on_a_cleaned_environment(monkeypatch, cleanup_script, capsys):
    monkeypatch.setattr(
        cleanup_script, "cleanup_range",
        lambda range_id, lifecycle=None, manifest_path=None: {
            "status": "cleaned", "verified": True, "message": "Nothing to clean.",
        },
    )

    assert run_cleanup_script(monkeypatch) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "cleaned"
    assert cleanup_script.logging_set_up == ["lifecycle", "janitor"]  # both trails, before the cleanup


def test_the_cleanup_script_passes_the_manifest_on(monkeypatch, cleanup_script):
    seen = {}

    def cleaned(range_id, lifecycle=None, manifest_path=None):
        seen.update(range_id=range_id, manifest_path=manifest_path)
        return {"status": "cleaned", "verified": True, "message": "Nothing to clean."}

    monkeypatch.setattr(cleanup_script, "cleanup_range", cleaned)

    assert run_cleanup_script(monkeypatch, "--manifest", "dev/manifest.json") == 0
    assert seen == {"range_id": "range-001", "manifest_path": "dev/manifest.json"}


def test_the_cleanup_script_exits_one_when_checks_still_fail_after_the_cleanup(monkeypatch, cleanup_script, capsys):
    """The actions all passed, but the environment still doesn't match the baseline (out-of-surface
    residue): the exit code says the cleanup didn't fully succeed, and the hints point at what's
    left and the 1.3 reset — not at a retry, which can't touch it."""

    monkeypatch.setattr(
        cleanup_script, "cleanup_range",
        lambda range_id, lifecycle=None, manifest_path=None: {
            "status": "cleaned", "verified": False,
            "message": "1 check(s) still fail after the cleanup.",
        },
    )

    assert run_cleanup_script(monkeypatch) == 1
    captured = capsys.readouterr()
    assert json.loads(captured.out)["verified"] is False  # stdout stays the report alone
    assert "verify_baseline.py range-001" in captured.err  # see what remains
    assert "reset_range.py range-001" in captured.err  # the 1.3 reset removes what the cleanup can't


def test_the_cleanup_script_exits_one_when_an_action_fails_and_prints_both_options(monkeypatch, cleanup_script, capsys):
    monkeypatch.setattr(
        cleanup_script, "cleanup_range",
        lambda range_id, lifecycle=None, manifest_path=None: {
            "status": "failed", "verified": False,
            "message": "1 action(s) failed; see containers[].actions.",
        },
    )

    assert run_cleanup_script(monkeypatch) == 1
    captured = capsys.readouterr()
    assert json.loads(captured.out)["status"] == "failed"  # stdout stays the report alone
    assert "cleanup_range.py range-001" in captured.err  # retry: idempotent
    assert "reset_range.py range-001" in captured.err  # fallback: the 1.3 reset


@pytest.mark.parametrize(
    "error",
    [
        BaselineError("bad manifest"),
        RangeOperationError(f"cannot clean containers that are not running: {TARGET}; start the range first"),
    ],
)
def test_the_cleanup_script_exits_two_when_the_cleanup_cant_be_made(monkeypatch, cleanup_script, capsys, error):
    """Not 1, which means an action failed, so a script gating on it can tell the two apart."""

    def failing(range_id, lifecycle=None, manifest_path=None):
        raise error

    monkeypatch.setattr(cleanup_script, "cleanup_range", failing)

    assert run_cleanup_script(monkeypatch) == 2
    assert f"error: {error}" in capsys.readouterr().err


def test_the_cleanup_script_points_at_the_trail_when_it_stops_part_way(monkeypatch, cleanup_script, capsys, tmp_path):
    """A target that went away mid-cleanup leaves no report, but every action made so far is on the trail."""
    trail = tmp_path / "lifecycle.log"
    record_logging_set_up(monkeypatch, cleanup_script, trail=trail)

    def stopped(range_id, lifecycle=None, manifest_path=None):
        error = RangeOperationError(f"cannot check container {SECOND}: Error response from daemon: No such container")
        error.cleanup_phase = "clean"  # as cleanup_range marks an error it stopped on
        raise error

    monkeypatch.setattr(cleanup_script, "cleanup_range", stopped)

    assert run_cleanup_script(monkeypatch) == 2
    assert f"It stopped part-way; what it did before that is logged in {trail}" in capsys.readouterr().err


@pytest.mark.parametrize(
    "error",
    [
        RunStillActiveError(f"run '{RUN}' is still running; the cleanup would kill its steps"),
        RangeOperationError(f"cannot tell whether run '{RUN}' is still going (connection refused)"),
    ],
)
def test_the_cleanup_script_refuses_a_run_that_is_still_going(monkeypatch, cleanup_script, capsys, error, tmp_path):
    """Exit 2, like any cleanup that can't be made. Nothing was touched, so there's no trail to point at."""
    record_logging_set_up(monkeypatch, cleanup_script, trail=tmp_path / "lifecycle.log")

    def refused(range_id, lifecycle=None, manifest_path=None):
        error.cleanup_phase = None  # as cleanup_range marks a refusal
        raise error

    monkeypatch.setattr(cleanup_script, "cleanup_range", refused)
    monkeypatch.setattr(sys, "argv", ["cleanup_range.py", RUN])

    assert cleanup_script.main() == 2
    err = capsys.readouterr().err
    assert f"error: {error}" in err
    assert "logged in" not in err

"""Baseline verification and in-place cleanup (story 1.6, tasks 1.6.3 and 1.6.4), with fakes.

Most tests fake the container inspection and mutation helpers: what they test is that every
manifest entry, the profile's copied config and the file changes become the right checks, that
the report names container and item on a failure, and that the cleanup turns the same findings
into the right actions — killing, deleting and restoring — confirming each one, and reporting
honestly when something wouldn't be fixed. The tests under "Talking to Docker" run the helpers
themselves against the shared FakeDocker (conftest.py), answering as real Docker does, including
when a target stops or Docker fails during the check. Nothing here reaches real Docker.
"""

import hashlib
import json
import sys
from pathlib import Path

import pytest

from conftest import DAEMON_DOWN, FakeDocker
from ocmer.config import settings
from ocmer.services import range_lifecycle
from ocmer.services import scenario_janitor as janitor
from ocmer.services.range_lifecycle import DOCKER_TIMEOUT_SECONDS, RangeNotFoundError, RangeOperationError
from ocmer.services.scenario_janitor import (
    BaselineError,
    ManagedFile,
    cleanup_range,
    load_baseline,
    verify_baseline,
)

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import cleanup_range as cleanup_range_cli  # noqa: E402
from scripts import verify_baseline as verify_baseline_cli  # noqa: E402

TARGET = "ocmer-range-001-linux-target-1"


class TargetDocker(FakeDocker):
    """The shared FakeDocker, also answering docker exec and docker diff the way real Docker does.

    exec answers exec_output for a running container, and diff answers diffs[container]. A missing
    container, or for exec one that isn't running, gets Docker's own error with exit code 1, as on
    Docker Desktop.
    """

    def __init__(self):
        super().__init__()
        self.exec_output = ""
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
    profile="baseline",
    apply=True,
):
    """Fake the container as the cleanup sees it, and the cleanup's mutations.

    Each container gets its own copy of the configured answers, as the real helpers
    read each target separately; commands are stripped as the real snapshot does.
    The cleanup's mutations are recorded in the returned state ("killed", "deleted",
    "restored") and, with apply=True (the default), they land on the container they
    were aimed at: killed PIDs leave the snapshot, deleted paths leave the globs, and
    a restored file matches its baseline again. With apply=False nothing lands, so
    the cleanup's confirmations fail — what the report does then is the point of
    those tests.
    """
    per_container: dict[str, dict] = {}

    def answers(container):
        if container not in per_container:
            per_container[container] = {
                "snapshot": {pid: command.strip() for pid, command in (snapshot or {}).items()},
                "digests": {**fresh_config_digests(profile), **(digests or {})},
                "owner_modes": dict(owner_modes or {}),
                "globs": {pattern: list(paths) for pattern, paths in (globs or {}).items()},
            }
        return per_container[container]

    state = {"killed": [], "deleted": [], "restored": []}
    monkeypatch.setattr(janitor, "_process_snapshot", lambda container: dict(answers(container)["snapshot"]))
    monkeypatch.setattr(janitor, "_file_digest", lambda container, target: answers(container)["digests"].get(target))
    monkeypatch.setattr(janitor, "_file_owner_mode", lambda container, target: answers(container)["owner_modes"].get(target))
    monkeypatch.setattr(janitor, "_glob", lambda container, pattern: list(answers(container)["globs"].get(pattern, [])))

    def kill(container, pids):
        state["killed"].extend(pids)
        if apply:
            for pid in pids:
                answers(container)["snapshot"].pop(pid, None)

    def delete(container, paths):
        state["deleted"].extend(paths)
        if apply:
            for found in answers(container)["globs"].values():
                found[:] = [path for path in found if path not in paths]

    def restore(container, file):
        state["restored"].append((container, file.target))
        if apply:
            answers(container)["digests"][file.target] = file.sha256
            if file.owner is not None or file.mode is not None:
                answers(container)["owner_modes"][file.target] = (file.owner or "root:root", file.mode or "644")

    monkeypatch.setattr(janitor, "_kill_processes", kill)
    monkeypatch.setattr(janitor, "_delete_paths", delete)
    monkeypatch.setattr(janitor, "_restore_file", restore)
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
    """The cleanup is idempotent: nothing to do is a cleaned environment, not an error."""
    manifest = write_baseline(tmp_path, {"artifacts": ["/tmp/*"]})
    state = fake_cleaning(monkeypatch, globs={"/tmp/*": []})

    report = cleanup_range("range-001", lifecycle=FakeLifecycle(), manifest_path=manifest)

    assert report["status"] == "cleaned"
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
    assert report["message"] == "2 action(s) done in place; the targets keep running."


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
    """The script reports its own PID first; PID 1, the snapshot shell and empty lines drop out."""
    docker.containers[TARGET] = "running"
    docker.exec_output = "self 77\n1 sleep infinity \n77 sh -c echo self \n123 sleep 5000 \n456 \n"

    assert janitor._process_snapshot(TARGET) == {123: "sleep 5000"}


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


def test_a_cleanup_step_that_hangs_stops_at_the_quick_time_limit(docker):
    docker.containers[TARGET] = "running"
    docker.hang = {"exec"}

    with pytest.raises(RangeOperationError, match="timed out"):
        janitor._kill_processes(TARGET, [123])
    assert docker.limits("exec") == {DOCKER_TIMEOUT_SECONDS}


# ---- The script


@pytest.fixture
def script(monkeypatch):
    monkeypatch.setattr(verify_baseline_cli, "DockerComposeRangeLifecycle", FakeLifecycle)
    monkeypatch.setattr(verify_baseline_cli, "setup_lifecycle_logging", lambda: None)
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
    out = capsys.readouterr().out
    assert "cleanup_range.py range-001" in out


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
    monkeypatch.setattr(cleanup_range_cli, "setup_lifecycle_logging", lambda: None)
    return cleanup_range_cli


def run_cleanup_script(monkeypatch, *args):
    monkeypatch.setattr(sys, "argv", ["cleanup_range.py", "range-001", *args])
    return cleanup_range_cli.main()


def test_the_cleanup_script_exits_zero_on_a_cleaned_environment(monkeypatch, cleanup_script, capsys):
    monkeypatch.setattr(
        cleanup_script, "cleanup_range",
        lambda range_id, lifecycle=None, manifest_path=None: {"status": "cleaned", "message": "Nothing to clean."},
    )

    assert run_cleanup_script(monkeypatch) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "cleaned"


def test_the_cleanup_script_passes_the_manifest_on(monkeypatch, cleanup_script):
    seen = {}

    def cleaned(range_id, lifecycle=None, manifest_path=None):
        seen.update(range_id=range_id, manifest_path=manifest_path)
        return {"status": "cleaned", "message": "Nothing to clean."}

    monkeypatch.setattr(cleanup_script, "cleanup_range", cleaned)

    assert run_cleanup_script(monkeypatch, "--manifest", "dev/manifest.json") == 0
    assert seen == {"range_id": "range-001", "manifest_path": "dev/manifest.json"}


def test_the_cleanup_script_exits_one_when_an_action_fails_and_prints_both_options(monkeypatch, cleanup_script, capsys):
    monkeypatch.setattr(
        cleanup_script, "cleanup_range",
        lambda range_id, lifecycle=None, manifest_path=None: {"status": "failed", "message": "1 action(s) failed; see containers[].actions."},
    )

    assert run_cleanup_script(monkeypatch) == 1
    out = capsys.readouterr().out
    assert "cleanup_range.py range-001" in out  # retry: idempotent
    assert "reset_range.py range-001" in out  # fallback: the 1.3 reset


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

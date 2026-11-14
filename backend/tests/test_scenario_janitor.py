"""Baseline verification (story 1.6, task 1.6.3), with fakes instead of Docker.

The checks themselves run against faked container inspection: what is tested here is
that every manifest entry becomes the right check, that the report names container and
item on a failure, and that manifest problems, stopped containers and unknown ranges
are reported as errors instead of answers.
"""

import hashlib
import json
import sys
from pathlib import Path

import pytest

from ocmer.services import scenario_janitor as janitor
from ocmer.services.range_lifecycle import RangeNotFoundError, RangeOperationError
from ocmer.services.scenario_janitor import BaselineError, load_baseline, verify_baseline

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import verify_baseline as verify_baseline_cli  # noqa: E402


class FakeLifecycle:
    """Answers status() with the containers and profile the test sets up."""

    def __init__(self, containers=("ocmer-range-001-linux-target-1",), profile="baseline"):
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


def fake_inspection(monkeypatch, snapshot=None, digests=None, owner_modes=None, globs=None):
    """Point every container inspection at canned answers, keyed by target or pattern."""
    monkeypatch.setattr(janitor, "_process_snapshot", lambda container: snapshot or {})
    monkeypatch.setattr(janitor, "_file_digest", lambda container, target: (digests or {}).get(target))
    monkeypatch.setattr(janitor, "_file_owner_mode", lambda container, target: (owner_modes or {}).get(target))
    monkeypatch.setattr(janitor, "_glob", lambda container, pattern: (globs or {}).get(pattern, []))


def failed_checks(report):
    return [
        check
        for container in report["containers"]
        for check in container["checks"]
        if check["status"] == "fail"
    ]


# ---- A clean target


def test_a_fresh_target_matches_the_baseline(tmp_path, monkeypatch):
    manifest = write_baseline(tmp_path, {"files": [], "processes": [], "artifacts": ["/tmp/*"]})
    fake_inspection(monkeypatch, globs={"/tmp/*": []})

    report = verify_baseline("range-001", lifecycle=FakeLifecycle(), manifest_path=manifest)

    assert report["status"] == "clean"
    assert report["checks"]["failed"] == 0
    assert report["message"] == "Environment matches the baseline."


def test_every_container_is_checked(tmp_path, monkeypatch):
    manifest = write_baseline(tmp_path, {"files": [], "processes": [], "artifacts": []})

    def snapshot(container):
        return {123: "sleep 5000"} if container.endswith("-2") else {}

    monkeypatch.setattr(janitor, "_process_snapshot", snapshot)
    lifecycle = FakeLifecycle(containers=("ocmer-range-001-linux-target-1", "ocmer-range-001-linux-target-2"))

    report = verify_baseline("range-001", lifecycle=lifecycle, manifest_path=manifest)

    assert report["status"] == "dirty"
    assert [c["status"] for c in report["containers"]] == ["clean", "dirty"]
    assert report["checks"] == {"passed": 1, "failed": 1}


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
    fake_inspection(monkeypatch, digests={"/etc/target.conf": sha256("tampered\n")})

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


# ---- Errors, not answers


def test_a_range_that_is_not_running_cannot_be_verified(tmp_path):
    class StoppedLifecycle(FakeLifecycle):
        def status(self, range_id):
            report = super().status(range_id)
            report["containers"] = [{"name": "ocmer-range-001-linux-target-1", "status": "exited"}]
            return report

    with pytest.raises(RangeOperationError, match="start the range first"):
        verify_baseline("range-001", lifecycle=StoppedLifecycle(), manifest_path=tmp_path / "manifest.json")


def test_a_range_without_containers_is_not_found():
    with pytest.raises(RangeNotFoundError):
        verify_baseline("range-001", lifecycle=FakeLifecycle(containers=()), manifest_path=None)


def test_a_range_with_no_recorded_profile_needs_an_explicit_baseline(tmp_path, monkeypatch):
    fake_inspection(monkeypatch)
    lifecycle = FakeLifecycle(profile="unknown")

    with pytest.raises(BaselineError, match="no recorded profile"):
        verify_baseline("range-001", lifecycle=lifecycle)

    manifest = write_baseline(tmp_path, {})
    report = verify_baseline("range-001", lifecycle=lifecycle, manifest_path=manifest)
    assert report["status"] == "clean"


def test_the_baseline_comes_from_the_ranges_profile(monkeypatch):
    """Without an override the manifest is the profile's committed one."""
    monkeypatch.setattr(janitor, "_process_snapshot", lambda container: {})
    monkeypatch.setattr(janitor, "_file_digest", lambda container, target: None)
    monkeypatch.setattr(janitor, "_file_owner_mode", lambda container, target: None)
    monkeypatch.setattr(janitor, "_glob", lambda container, pattern: [])

    report = verify_baseline("range-001", lifecycle=FakeLifecycle(profile="lab"))

    assert report["profile"] == "lab"
    assert report["status"] == "clean"  # the committed lab baseline: no files, disposable paths empty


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


# ---- The inspection itself


def test_the_process_snapshot_reads_pid_and_command_line(monkeypatch):
    """One docker exec, parsed host-side; PID 1, the snapshot shell and empty lines drop out."""
    seen = {}

    def fake_exec(container, script):
        seen["script"] = script
        return 0, "123 sleep 5000 \n456 \n1 sleep infinity \n"

    monkeypatch.setattr(janitor, "_docker_exec", fake_exec)

    assert janitor._process_snapshot("c1") == {123: "sleep 5000"}
    assert "/proc/[0-9]*/cmdline" in seen["script"]
    assert "$$" in seen["script"]  # the snapshot must not see its own shell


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


def test_the_script_exits_one_on_a_dirty_environment_and_points_at_the_reset(monkeypatch, script, capsys):
    monkeypatch.setattr(
        script, "verify_baseline",
        lambda range_id, lifecycle=None, manifest_path=None: {"status": "dirty", "message": "1 check(s) failed; see containers[].checks."},
    )

    assert run_script(monkeypatch) == 1
    out = capsys.readouterr().out
    assert "reset_range.py range-001" in out


def test_the_script_exits_one_with_an_error_message(monkeypatch, script, capsys):
    def failing(range_id, lifecycle=None, manifest_path=None):
        raise BaselineError("bad manifest")

    monkeypatch.setattr(script, "verify_baseline", failing)

    assert run_script(monkeypatch, "--manifest", "/tmp/missing.json") == 1
    assert "error: bad manifest" in capsys.readouterr().err

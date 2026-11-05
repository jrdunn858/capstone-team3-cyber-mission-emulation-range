"""GET /api/ranges and GET /api/ranges/{range_id} (5.11.1): every range, its run and whether it needs attention.

A fake lifecycle stands in for Docker, and the runs are real. Needs a running PostgreSQL (see README).
Skipped if it can't connect.
"""

import logging

import psycopg
import pytest

from ocmer.api.app import app
from ocmer.api.deps import get_conn, get_lifecycle
from ocmer.api.routes import ranges as ranges_routes
from ocmer.api.schemas import range_examples
from ocmer.api.schemas.scenarios import Scenario
from ocmer.config import settings
from ocmer.db.runs import create_run, finish_run, mark_run_started
from ocmer.db.scenarios import save_scenario
from ocmer.services.range_lifecycle import InvalidRangeError, RangeNotFoundError, RangeOperationError

DOCKER_ERROR = "command timed out after 10 seconds: docker ps -a --format {{.Names}}"
UNAVAILABLE = range_examples.RANGES_UNAVAILABLE
FINISHED_STATUSES = ["passed", "failed", "killed", "error"]
NO_RUN_RECORD = "Named like a run's environment, but no run has this ID."


class FakeLifecycle:
    """Answers list and status from a small state.

    It has no other methods, so an endpoint that tried to change a range would fail its test.
    """

    def __init__(self):
        self.reports = {}
        self.failure = None

    def add(self, range_id, status="stopped", containers=1, profile="baseline"):
        state = "stopped" if status == "partial" else status
        self.reports[range_id] = {
            "range_id": range_id,
            "status": status,
            "active": status == "running",
            "profile": profile,
            "replicas": containers,
            "created_at": "2026-10-26T10:00:00.123456+00:00",
            "last_started_at": "2026-10-26T10:01:00+00:00",
            "last_stopped_at": None,
            "containers": [{"name": f"ocmer-{range_id}-linux-target-{n + 1}", "status": state} for n in range(containers)],
            "network": {"name": f"ocmer-{range_id}-network", "exists": status != "missing"},
            "message": f"Environment is {status}.",
        }

    def list(self):
        if self.failure:
            raise self.failure
        ranges = [
            {
                "range_id": report["range_id"],
                "status": report["status"],
                "active": report["active"],
                "containers": len(report["containers"]),
                "profile": report["profile"],
            }
            for _, report in sorted(self.reports.items())
        ]
        return {"ranges": ranges, "active_ranges": [], "message": ""}

    def status(self, range_id):
        if self.failure:
            raise self.failure
        if range_id != range_id.lower():
            raise InvalidRangeError(f"range_id must be lowercase (got {range_id!r})")
        if range_id not in self.reports:
            raise RangeNotFoundError(f"no range with range_id {range_id!r} exists")
        return self.reports[range_id]


class FakeSampler:
    """Stands in for collect_resource_sample: records what it was asked to measure and answers as set up."""

    def __init__(self):
        self.result = {"cpu_percent": 41.5, "memory_mb": 410.0}
        self.calls = []

    def __call__(self, run_id, range_id, lifecycle):
        self.calls.append((run_id, range_id))
        return self.result


@pytest.fixture
def lifecycle(api_client):
    fake = FakeLifecycle()
    app.dependency_overrides[get_lifecycle] = lambda: fake
    yield fake
    app.dependency_overrides.pop(get_lifecycle, None)


@pytest.fixture(autouse=True)
def sampler(monkeypatch):
    """So no test runs docker stats. Patching subprocess wouldn't stop it: collect_resource_sample's
    runner defaults to subprocess.run as it was when the function was defined."""
    fake = FakeSampler()
    monkeypatch.setattr(ranges_routes, "collect_resource_sample", fake)
    return fake


@pytest.fixture
def plan_id(conn, example_data):
    """The example scenario, saved as a test plan."""
    return save_scenario(conn, Scenario.model_validate(example_data))


def add_run(conn, plan_id, run_key, status):
    create_run(conn, plan_id, run_key=run_key)
    if status == "pending":
        return
    mark_run_started(conn, run_key)
    if status == "running":
        return
    kill_record = {"killed_by": "operator", "kill_reason": "not needed"} if status == "killed" else {}
    finish_run(conn, run_key, status, **kill_record)


def only_range(api_client):
    [entry] = api_client.get("/api/ranges").json()
    return entry


def test_no_ranges_is_an_empty_list(api_client, lifecycle):
    response = api_client.get("/api/ranges")

    assert response.status_code == 200
    assert response.json() == []


def test_a_manual_range_has_no_run_and_no_flag(api_client, lifecycle):
    lifecycle.add("range-001", containers=2, profile="lab")

    assert api_client.get("/api/ranges").json() == [
        {
            "range_id": "range-001",
            "status": "stopped",
            "container_count": 2,
            "profile": "lab",
            "run_id": None,
            "run_status": None,
            "flag": None,
        }
    ]


@pytest.mark.parametrize("run_status", ["pending", "running"])
def test_the_range_of_an_active_run_shows_the_run_and_has_no_flag(api_client, lifecycle, conn, plan_id, run_status):
    add_run(conn, plan_id, "run-0001", run_status)
    lifecycle.add("run-0001", "running")

    entry = only_range(api_client)

    assert (entry["run_id"], entry["run_status"], entry["flag"]) == ("run-0001", run_status, None)


@pytest.mark.parametrize("range_status", ["created", "stopped", "partial", "missing"])
def test_a_running_run_whose_environment_is_not_running_is_flagged(
    api_client, lifecycle, conn, plan_id, range_status
):
    add_run(conn, plan_id, "run-0001", "running")
    lifecycle.add("run-0001", range_status, containers=0 if range_status == "missing" else 1)

    flag = f"Its run is running, but this environment's status is {range_status}."
    assert only_range(api_client)["flag"] == flag
    assert api_client.get("/api/ranges/run-0001").json()["flag"] == flag


@pytest.mark.parametrize("range_status", ["created", "stopped", "partial", "missing"])
def test_a_pending_run_has_not_started_so_its_environment_is_not_flagged(
    api_client, lifecycle, conn, plan_id, range_status
):
    add_run(conn, plan_id, "run-0001", "pending")
    lifecycle.add("run-0001", range_status, containers=0 if range_status == "missing" else 1)

    assert only_range(api_client)["flag"] is None


@pytest.mark.parametrize("run_status", FINISHED_STATUSES)
@pytest.mark.parametrize("range_status", ["running", "created", "stopped", "partial"])
def test_the_range_of_a_finished_run_is_flagged_with_the_reason(
    api_client, lifecycle, conn, plan_id, run_status, range_status
):
    add_run(conn, plan_id, "run-0001", run_status)
    lifecycle.add("run-0001", range_status)

    entry = only_range(api_client)

    assert (entry["run_id"], entry["run_status"]) == ("run-0001", run_status)
    assert entry["flag"] == f"Its run has finished ({run_status}), but this environment still exists."


def test_a_range_named_as_a_run_with_no_run_record_is_flagged(api_client, lifecycle):
    lifecycle.add("run-0001")

    entry = only_range(api_client)

    assert (entry["run_id"], entry["run_status"], entry["flag"]) == (None, None, NO_RUN_RECORD)


def test_a_range_is_matched_to_its_run_by_id_whatever_the_id_looks_like(api_client, lifecycle, conn, plan_id):
    # The database doesn't require the run- prefix, so a run's range may not have it.
    add_run(conn, plan_id, "custom-0001", "failed")
    lifecycle.add("custom-0001")

    entry = only_range(api_client)

    assert (entry["run_id"], entry["run_status"]) == ("custom-0001", "failed")
    assert entry["flag"] == "Its run has finished (failed), but this environment still exists."


def test_a_missing_range_is_not_flagged_since_nothing_is_left(api_client, lifecycle, conn, plan_id):
    add_run(conn, plan_id, "run-0001", "failed")
    lifecycle.add("run-0001", "missing", containers=0)
    lifecycle.add("run-0002", "missing", containers=0)

    assert [entry["flag"] for entry in api_client.get("/api/ranges").json()] == [None, None]


def test_ranges_that_need_attention_come_first_then_by_id(api_client, lifecycle, conn, plan_id):
    add_run(conn, plan_id, "run-0003", "running")
    add_run(conn, plan_id, "run-0004", "failed")
    for range_id in ("range-001", "run-0002", "run-0004", "zzz-range"):
        lifecycle.add(range_id)
    lifecycle.add("run-0003", "running")

    assert [entry["range_id"] for entry in api_client.get("/api/ranges").json()] == [
        "run-0002",
        "run-0004",
        "range-001",
        "run-0003",
        "zzz-range",
    ]


def test_one_range_has_its_containers_network_and_times(api_client, lifecycle, sampler):
    lifecycle.add("range-001", containers=2, profile="lab")

    response = api_client.get("/api/ranges/range-001")

    assert response.status_code == 200
    assert response.json() == {
        "range_id": "range-001",
        "status": "stopped",
        "container_count": 2,
        "profile": "lab",
        "run_id": None,
        "run_status": None,
        "flag": None,
        "created_at": "2026-10-26T10:00:00.123456Z",
        "last_started_at": "2026-10-26T10:01:00Z",
        "last_stopped_at": None,
        "containers": [
            {"name": "ocmer-range-001-linux-target-1", "status": "stopped"},
            {"name": "ocmer-range-001-linux-target-2", "status": "stopped"},
        ],
        "network": {"name": "ocmer-range-001-network", "exists": True},
        "cpu_percent": None,
        "memory_mb": None,
    }
    # Only a running range has anything to measure.
    assert sampler.calls == []


def test_one_range_shows_its_run_and_flag(api_client, lifecycle, conn, plan_id):
    add_run(conn, plan_id, "run-0001", "killed")
    lifecycle.add("run-0001")

    body = api_client.get("/api/ranges/run-0001").json()

    assert (body["run_id"], body["run_status"]) == ("run-0001", "killed")
    assert body["flag"] == "Its run has finished (killed), but this environment still exists."


def test_a_running_range_has_its_current_cpu_and_memory(api_client, lifecycle, sampler):
    lifecycle.add("range-001", "running")

    body = api_client.get("/api/ranges/range-001").json()

    assert (body["cpu_percent"], body["memory_mb"]) == (41.5, 410.0)
    assert sampler.calls == [("range-001", "range-001")]


def test_a_running_range_that_cant_be_measured_still_answers(api_client, lifecycle, sampler):
    lifecycle.add("range-001", "running")
    sampler.result = None

    response = api_client.get("/api/ranges/range-001")

    assert response.status_code == 200
    assert (response.json()["cpu_percent"], response.json()["memory_mb"]) == (None, None)


def test_a_measurement_docker_only_partly_answered_keeps_the_part_it_has(api_client, lifecycle, sampler):
    lifecycle.add("range-001", "running")
    sampler.result = {"cpu_percent": None, "memory_mb": 410.0}

    body = api_client.get("/api/ranges/range-001").json()

    assert (body["cpu_percent"], body["memory_mb"]) == (None, 410.0)


@pytest.mark.parametrize("range_id", ["range-unknown", "Not_Valid"])
def test_an_unknown_or_malformed_range_id_is_a_404(api_client, lifecycle, range_id):
    response = api_client.get(f"/api/ranges/{range_id}")

    assert response.status_code == 404
    assert response.json() == {"detail": f"Range {range_id} not found"}


@pytest.mark.parametrize("path", ["/api/ranges", "/api/ranges/range-001"])
def test_docker_failing_is_a_502_with_the_details_only_in_the_log(api_client, lifecycle, caplog, path):
    lifecycle.add("range-001")
    lifecycle.failure = RangeOperationError(DOCKER_ERROR)

    with caplog.at_level(logging.ERROR, logger="uvicorn.error"):
        response = api_client.get(path)

    assert response.status_code == 502
    assert response.json() == UNAVAILABLE
    assert DOCKER_ERROR in caplog.text


@pytest.mark.parametrize("path", ["/api/ranges", "/api/ranges/range-001"])
def test_a_backend_without_the_repositorys_files_is_a_502(api_client, monkeypatch, tmp_path, path):
    # The real get_lifecycle: it can't be created without the Compose file.
    monkeypatch.setattr(settings, "compose_file", tmp_path / "no-such-file.yaml")

    response = api_client.get(path)

    assert response.status_code == 502
    assert response.json() == UNAVAILABLE


def test_an_unreachable_database_is_a_503(api_client, lifecycle):
    def unreachable():
        raise psycopg.OperationalError("connection failed")

    app.dependency_overrides[get_conn] = unreachable

    response = api_client.get("/api/ranges")

    assert response.status_code == 503
    assert response.json() == {"detail": "The database is not reachable."}


@pytest.mark.parametrize("method", ["post", "put", "patch", "delete"])
@pytest.mark.parametrize("path", ["/api/ranges", "/api/ranges/range-001"])
def test_the_endpoints_only_read(api_client, lifecycle, method, path):
    lifecycle.add("range-001")

    assert getattr(api_client, method)(path).status_code == 405

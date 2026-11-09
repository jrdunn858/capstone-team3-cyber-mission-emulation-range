"""Epic 4.5.3/4.5.4: failure reporting and cross-run isolation tests.

Unit/API tests work without PostgreSQL. The last three tests use the project's
existing conn/api_client fixtures and require a running PostgreSQL server.
"""

from copy import deepcopy

import pytest
from fastapi.testclient import TestClient

from ocmer.api.app import app
from ocmer.api.deps import get_conn
from ocmer.api.schemas import run_examples
from ocmer.api.schemas.runs import RunDetail, RunStatus, TestCaseOutcome as CaseOutcome
from ocmer.api.schemas.scenarios import Scenario
from ocmer.db.runs import build_test_plan, finish_run, mark_run_started, record_test_result
from ocmer.db.scenarios import save_scenario
from ocmer.services.failure_reporting import (
    FailureReportConflict,
    FailureReportIntegrityError,
    FailureRunNotFound,
    FailureTestNotFound,
    failure_context_from_run,
    get_failure_case_context,
    get_failure_context,
)


def make_run(run_id="run-a", *, config=None, status="failed", second_failure=False):
    """Create a realistic saved RunDetail with two distinct test cases."""
    data = deepcopy(run_examples.RUN_DETAIL)
    data["run_id"] = run_id
    data["status"] = status
    data["environment_config"] = (
        {"profile": "baseline", "replicas": "1", "os_version": "ubuntu-22.04"}
        if config is None else config
    )
    if second_failure:
        data["test_cases"][0]["result"] = "error"
        data["test_cases"][0]["actual_outcome"] = "Connection timed out"
    return RunDetail.model_validate(data)


def test_453_failed_run_returns_run_test_and_environment():
    report = failure_context_from_run(make_run())
    assert report.run.run_id == "run-a"
    assert report.run.status is RunStatus.FAILED
    assert report.run.scenario_id == "scn-ssh-weak-creds"
    assert report.environment.complete is True
    assert report.environment.target_template == "linux-basic"
    assert report.environment.settings["profile"] == "baseline"
    assert [case.test_case_id for case in report.failed_tests] == ["tc-02"]
    assert report.failed_tests[0].result is CaseOutcome.FAIL


def test_453_multiple_failed_tests_are_distinguishable():
    report = failure_context_from_run(make_run(second_failure=True))
    assert [test.test_case_id for test in report.failed_tests] == ["tc-01", "tc-02"]
    assert [test.result for test in report.failed_tests] == [CaseOutcome.ERROR, CaseOutcome.FAIL]
    assert report.failed_tests[0].actual_outcome == "Connection timed out"
    assert report.failed_tests[1].actual_outcome == "Authentication rejected"


def test_453_unknown_run_returns_nothing(monkeypatch):
    lookups = []

    def lookup(_conn, run_id):
        lookups.append(run_id)
        return None

    monkeypatch.setattr("ocmer.services.failure_reporting.get_run_detail", lookup)
    with pytest.raises(FailureRunNotFound):
        get_failure_context(None, "run-unknown")
    assert lookups == ["run-unknown"]


def test_453_database_cannot_substitute_another_run(monkeypatch):
    monkeypatch.setattr(
        "ocmer.services.failure_reporting.get_run_detail",
        lambda _conn, _run_id: make_run("run-b"),
    )
    with pytest.raises(FailureReportIntegrityError):
        get_failure_context(None, "run-a")


def test_453_single_failed_test_retrieves_its_run_only(monkeypatch):
    run = make_run("run-b", config={"profile": "lab", "replicas": "3"})
    monkeypatch.setattr(
        "ocmer.services.failure_reporting.get_run_detail",
        lambda _conn, _run_id: run,
    )
    result = get_failure_case_context(None, "run-b", "tc-02")
    assert result.run.run_id == "run-b"
    assert result.failed_test.test_case_id == "tc-02"
    assert result.environment.settings["profile"] == "lab"


def test_453_passed_test_cannot_be_presented_as_failure(monkeypatch):
    monkeypatch.setattr(
        "ocmer.services.failure_reporting.get_run_detail",
        lambda _conn, _run_id: make_run(),
    )
    with pytest.raises(FailureTestNotFound):
        get_failure_case_context(None, "run-a", "tc-01")


def test_453_nonfailed_run_is_rejected():
    with pytest.raises(FailureReportConflict):
        failure_context_from_run(make_run(status="passed"))


def test_453_not_run_tests_are_not_mislabeled_as_failures():
    data = make_run().model_dump()
    data["test_cases"][0]["result"] = "not_run"
    report = failure_context_from_run(RunDetail.model_validate(data))
    assert [t.test_case_id for t in report.failed_tests] == ["tc-02"]
    assert [t.test_case_id for t in report.not_run_tests] == ["tc-01"]


def test_454_different_environment_configs_are_not_mixed():
    first = failure_context_from_run(make_run("run-a", config={
        "profile": "baseline", "replicas": "1", "ssh_password_auth": "yes",
    }))
    second = failure_context_from_run(make_run("run-b", config={
        "profile": "lab", "replicas": "2", "ssh_password_auth": "no",
    }))
    assert first.run.run_id == "run-a"
    assert second.run.run_id == "run-b"
    assert first.environment.settings["ssh_password_auth"] == "yes"
    assert second.environment.settings["ssh_password_auth"] == "no"
    assert first.environment.settings["profile"] != second.environment.settings["profile"]


def test_454_missing_environment_is_explicitly_incomplete():
    report = failure_context_from_run(make_run(config={}))
    assert report.environment.complete is False
    assert report.environment.settings is None
    assert "environment_config" in report.environment.missing_fields
    assert report.failed_tests[0].test_case_id == "tc-02"


def test_454_missing_provisioning_keys_are_not_invented():
    report = failure_context_from_run(make_run(config={"os_version": "ubuntu-22.04"}))
    assert report.environment.complete is False
    assert report.environment.settings == {"os_version": "ubuntu-22.04"}
    assert "environment_config.profile" in report.environment.missing_fields
    assert "environment_config.replicas" in report.environment.missing_fields
    assert "profile" not in report.environment.settings


def test_454_bad_replica_value_is_incomplete():
    report = failure_context_from_run(make_run(config={"profile": "lab", "replicas": "0"}))
    assert report.environment.complete is False
    assert "environment_config.replicas" in report.environment.missing_fields


@pytest.fixture
def fake_failure_api(monkeypatch):
    """Use the real FastAPI routes with a fake database lookup, no PostgreSQL."""
    saved = {
        "run-a": make_run("run-a"),
        "run-b": make_run("run-b", config={"profile": "lab", "replicas": "3"}, second_failure=True),
        "run-empty": make_run("run-empty", config={}),
        "run-passed": make_run("run-passed", status="passed"),
    }
    monkeypatch.setattr(
        "ocmer.services.failure_reporting.get_run_detail",
        lambda _conn, run_id: saved.get(run_id),
    )
    app.dependency_overrides[get_conn] = lambda: object()
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.pop(get_conn, None)


def test_453_api_gets_failed_run_context(fake_failure_api):
    response = fake_failure_api.get("/api/runs/run-a/failure-context")
    assert response.status_code == 200
    data = response.json()
    assert data["run"]["run_id"] == "run-a"
    assert data["environment"]["complete"] is True
    assert [t["test_case_id"] for t in data["failed_tests"]] == ["tc-02"]


def test_453_api_gets_two_distinct_failures(fake_failure_api):
    response = fake_failure_api.get("/api/runs/run-b/failure-context")
    assert response.status_code == 200
    assert [t["test_case_id"] for t in response.json()["failed_tests"]] == ["tc-01", "tc-02"]
    one = fake_failure_api.get("/api/runs/run-b/failure-context/tc-01")
    assert one.status_code == 200
    assert one.json()["failed_test"]["test_case_id"] == "tc-01"
    assert one.json()["environment"]["settings"]["profile"] == "lab"


def test_453_api_rejects_unknown_run_and_nonfailed_test(fake_failure_api):
    assert fake_failure_api.get("/api/runs/run-unknown/failure-context").status_code == 404
    assert fake_failure_api.get("/api/runs/run-a/failure-context/tc-01").status_code == 404
    assert fake_failure_api.get("/api/runs/run-passed/failure-context").status_code == 409


def test_454_api_does_not_hide_missing_config(fake_failure_api):
    response = fake_failure_api.get("/api/runs/run-empty/failure-context")
    assert response.status_code == 200
    assert response.json()["environment"]["complete"] is False
    assert response.json()["environment"]["settings"] is None


def test_454_api_different_runs_return_their_own_config(fake_failure_api):
    a = fake_failure_api.get("/api/runs/run-a/failure-context").json()
    b = fake_failure_api.get("/api/runs/run-b/failure-context").json()
    assert a["run"]["run_id"] != b["run"]["run_id"]
    assert a["environment"]["settings"]["profile"] == "baseline"
    assert b["environment"]["settings"]["profile"] == "lab"


def test_454_api_rejects_mismatched_database_result_without_leak(monkeypatch):
    # Simulate an incorrect query implementation returning another run.
    monkeypatch.setattr(
        "ocmer.services.failure_reporting.get_run_detail",
        lambda _conn, _run_id: make_run(
            "run-secret", config={"profile": "private-profile", "replicas": "1"}
        ),
    )
    app.dependency_overrides[get_conn] = lambda: object()
    try:
        response = TestClient(app).get("/api/runs/run-a/failure-context")
    finally:
        app.dependency_overrides.pop(get_conn, None)
    assert response.status_code == 500
    assert "run-secret" not in response.text
    assert "private-profile" not in response.text



# PostgreSQL integration checks: the project's conn/api_client fixtures skip
# these when PostgreSQL is not running. All created test records roll back.

def test_454_database_reports_two_configs_without_leaks(conn, example_data):
    save_scenario(conn, Scenario.model_validate(example_data))

    for run_id, profile, failed_test in [
        ("run-454-a", "baseline", "tc-01"),
        ("run-454-b", "lab", "tc-02"),
    ]:
        plan = build_test_plan(
            conn, example_data["scenario_id"], run_key=run_id,
            profile=profile, replicas=2,
        )
        mark_run_started(conn, plan.run_key)
        record_test_result(conn, run_id, failed_test, "fail", actual_outcome=f"Failed {failed_test}")
        finish_run(conn, run_id, "failed")

    first = get_failure_context(conn, "run-454-a")
    second = get_failure_context(conn, "run-454-b")
    assert first.environment.complete is True
    assert second.environment.complete is True
    assert first.environment.settings["profile"] == "baseline"
    assert second.environment.settings["profile"] == "lab"
    assert [t.test_case_id for t in first.failed_tests] == ["tc-01"]
    assert [t.test_case_id for t in second.failed_tests] == ["tc-02"]

    with pytest.raises(FailureTestNotFound):
        get_failure_case_context(conn, "run-454-a", "tc-02")
    with pytest.raises(FailureRunNotFound):
        get_failure_context(conn, "run-does-not-exist")


def test_453_database_api_returns_correct_failure_context(conn, api_client, example_data):
    save_scenario(conn, Scenario.model_validate(example_data))
    plan = build_test_plan(conn, example_data["scenario_id"], run_key="run-453-api", profile="lab", replicas=3)
    mark_run_started(conn, plan.run_key)
    record_test_result(conn, plan.run_key, "tc-02", "error", actual_outcome="Timed out")
    finish_run(conn, plan.run_key, "failed")

    result = api_client.get("/api/runs/run-453-api/failure-context")
    assert result.status_code == 200
    data = result.json()
    assert data["run"]["run_id"] == plan.run_key
    assert data["environment"]["settings"]["profile"] == "lab"
    assert data["environment"]["settings"]["replicas"] == "3"
    assert data["environment"]["complete"] is True
    assert data["failed_tests"][0]["test_case_id"] == "tc-02"
    assert data["failed_tests"][0]["result"] == "error"


def test_454_database_missing_config_is_not_reported_complete(conn, api_client, example_data):
    from ocmer.db.runs import create_run

    data = deepcopy(example_data)
    data["environment_config"] = {}
    plan_id = save_scenario(conn, Scenario.model_validate(data))
    run = create_run(conn, plan_id, run_key="run-454-no-config")
    mark_run_started(conn, run.run_key)
    record_test_result(conn, run.run_key, "tc-02", "fail", actual_outcome="Mismatch")
    finish_run(conn, run.run_key, "failed")

    result = api_client.get("/api/runs/run-454-no-config/failure-context")
    assert result.status_code == 200
    environment = result.json()["environment"]
    assert environment["complete"] is False
    assert environment["settings"] is None
    assert "environment_config" in environment["missing_fields"]

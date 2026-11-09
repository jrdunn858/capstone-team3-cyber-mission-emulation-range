
"""Epic 4.5.1/4.5.2: snapshots, per-run isolation, and failed-test tracing."""

from copy import deepcopy

import pytest

from ocmer.api.schemas import run_examples
from ocmer.api.schemas.runs import RunDetail, TestCaseOutcome as CaseOutcome
from ocmer.api.schemas.scenarios import Scenario
from ocmer.db.runs import (
    build_test_plan,
    create_run,
    finish_run,
    mark_run_started,
    record_test_result,
)
from ocmer.db.scenarios import save_scenario
from ocmer.services.run_environment import (
    EnvironmentTraceError,
    EnvironmentTraceNotFound,
    get_environment_snapshot,
    record_provisioning_settings,
    snapshot_from_run,
    trace_failed_tests,
    trace_test,
    trace_test_from_run,
)


def example_run(*, run_id="run-001", environment_config=None) -> RunDetail:
    data = deepcopy(run_examples.RUN_DETAIL)
    data["run_id"] = run_id

    if environment_config is not None:
        data["environment_config"] = environment_config

    return RunDetail.model_validate(data)


# ============================================================
# Unit tests - no PostgreSQL required
# ============================================================

def test_451_captures_template_and_required_settings():
    snapshot = snapshot_from_run(example_run())

    assert snapshot.target_template == "linux-basic"
    assert snapshot.settings["os_version"] == "ubuntu-22.04"
    assert snapshot.run_id == "run-001"


def test_451_missing_settings_are_not_filled_from_another_run():
    snapshot = snapshot_from_run(
        example_run(environment_config={})
    )

    # Empty configuration is allowed; no unrelated defaults are used.
    assert dict(snapshot.settings) == {}


def test_451_snapshots_are_distinct_and_immutable():
    a = example_run(
        run_id="run-a",
        environment_config={"ssh_password_auth": "yes"},
    )
    b = example_run(
        run_id="run-b",
        environment_config={"ssh_password_auth": "no"},
    )

    a_snapshot = snapshot_from_run(a)
    b_snapshot = snapshot_from_run(b)

    assert a_snapshot.settings["ssh_password_auth"] == "yes"
    assert b_snapshot.settings["ssh_password_auth"] == "no"

    # Changing the original run must not change its captured snapshot.
    a.environment_config["ssh_password_auth"] = "changed"

    assert a_snapshot.settings["ssh_password_auth"] == "yes"

    with pytest.raises(TypeError):
        a_snapshot.settings["ssh_password_auth"] = "changed"


def test_452_failed_test_traces_to_same_runs_environment():
    trace = trace_test_from_run(
        example_run(),
        "tc-02",
    )

    assert trace.test_case_id == "tc-02"
    assert trace.result is CaseOutcome.FAIL
    assert trace.environment.run_id == trace.run_id == "run-001"
    assert trace.environment.settings["ssh_password_auth"] == "no"


def test_452_multiple_tests_reference_same_run_configuration():
    run = example_run()

    a = trace_test_from_run(run, "tc-01")
    b = trace_test_from_run(run, "tc-02")

    assert a.environment.run_id == b.environment.run_id == run.run_id
    assert dict(a.environment.settings) == dict(b.environment.settings)


def test_452_cannot_attach_a_test_to_another_run():
    with pytest.raises(
        EnvironmentTraceError,
        match="another run",
    ):
        trace_test_from_run(
            example_run(run_id="run-a"),
            "tc-02",
            expected_run_id="run-b",
        )


def test_452_unknown_test_cannot_access_configuration():
    with pytest.raises(
        EnvironmentTraceNotFound,
        match="does not belong",
    ):
        trace_test_from_run(
            example_run(),
            "tc-not-in-run",
        )


def test_452_unknown_run_cannot_access_configuration(monkeypatch):
    monkeypatch.setattr(
        "ocmer.services.run_environment.get_run_detail",
        lambda conn, key: None,
    )

    with pytest.raises(
        EnvironmentTraceNotFound,
        match="not found",
    ):
        get_environment_snapshot(
            None,
            "run-missing",
        )


def test_452_wrong_run_returned_by_database_is_rejected(monkeypatch):
    wrong = example_run(run_id="run-other")

    monkeypatch.setattr(
        "ocmer.services.run_environment.get_run_detail",
        lambda conn, key: wrong,
    )

    with pytest.raises(
        EnvironmentTraceError,
        match="different run",
    ):
        trace_test(
            None,
            "run-requested",
            "tc-02",
        )


def test_451_invalid_provisioning_options_are_rejected():
    invalid_options = [
        ("", 1),
        ("baseline", 0),
        ("baseline", True),
    ]

    for profile, replicas in invalid_options:
        with pytest.raises(EnvironmentTraceError):
            record_provisioning_settings(
                None,
                "run-001",
                profile=profile,
                replicas=replicas,
            )


# ============================================================
# Integration tests - PostgreSQL required
# ============================================================

def test_451_provisioning_overrides_captured_before_run_starts(
    conn,
    example_data,
):
    plan_id = save_scenario(
        conn,
        Scenario.model_validate(example_data),
    )

    plan = build_test_plan(
        conn,
        example_data["scenario_id"],
        run_key="run-451",
        profile="lab",
        replicas=2,
    )

    assert plan.plan_id == plan_id

    snapshot = get_environment_snapshot(
        conn,
        plan.run_key,
    )

    assert snapshot.settings["os_version"] == "ubuntu-22.04"
    assert snapshot.settings["ssh_password_auth"] == "yes"
    assert snapshot.settings["profile"] == "lab"
    assert snapshot.settings["replicas"] == "2"
    assert plan.status == "pending"


def test_451_different_runs_keep_different_effective_configurations(
    conn,
    example_data,
):
    save_scenario(
        conn,
        Scenario.model_validate(example_data),
    )

    first = build_test_plan(
        conn,
        example_data["scenario_id"],
        run_key="run-first",
        profile="baseline",
        replicas=1,
    )

    second = build_test_plan(
        conn,
        example_data["scenario_id"],
        run_key="run-second",
        profile="lab",
        replicas=3,
    )

    first_config = get_environment_snapshot(
        conn,
        first.run_key,
    ).settings

    second_config = get_environment_snapshot(
        conn,
        second.run_key,
    ).settings

    assert (
        first_config["profile"],
        first_config["replicas"],
    ) == ("baseline", "1")

    assert (
        second_config["profile"],
        second_config["replicas"],
    ) == ("lab", "3")

    assert first_config["os_version"] == second_config["os_version"]


def test_451_snapshot_does_not_change_when_scenario_is_edited(
    conn,
    example_data,
):
    save_scenario(
        conn,
        Scenario.model_validate(example_data),
    )

    plan = build_test_plan(
        conn,
        example_data["scenario_id"],
        run_key="run-before-edit",
    )

    modified = deepcopy(example_data)
    modified["environment_config"]["os_version"] = "ubuntu-24.04"

    save_scenario(
        conn,
        Scenario.model_validate(modified),
        update_existing=True,
    )

    snapshot = get_environment_snapshot(
        conn,
        plan.run_key,
    )

    assert snapshot.settings["os_version"] == "ubuntu-22.04"


def test_451_running_run_cannot_change_captured_config(
    conn,
    example_data,
):
    plan_id = save_scenario(
        conn,
        Scenario.model_validate(example_data),
    )

    run = create_run(
        conn,
        plan_id,
        run_key="run-started",
    )

    mark_run_started(
        conn,
        run.run_key,
    )

    with pytest.raises(
        EnvironmentTraceError,
        match="no longer pending",
    ):
        record_provisioning_settings(
            conn,
            run.run_key,
            profile="lab",
            replicas=2,
        )

    snapshot = get_environment_snapshot(
        conn,
        run.run_key,
    )

    assert "profile" not in snapshot.settings


def test_452_failed_result_points_to_correct_runs_config(
    conn,
    example_data,
):
    save_scenario(
        conn,
        Scenario.model_validate(example_data),
    )

    a = build_test_plan(
        conn,
        example_data["scenario_id"],
        run_key="run-452-a",
        profile="baseline",
    )

    b = build_test_plan(
        conn,
        example_data["scenario_id"],
        run_key="run-452-b",
        profile="lab",
    )

    for plan in (a, b):
        mark_run_started(
            conn,
            plan.run_key,
        )

        record_test_result(
            conn,
            plan.run_key,
            "tc-02",
            "fail",
            actual_outcome="Connection refused",
        )

        finish_run(
            conn,
            plan.run_key,
            "failed",
        )

    a_trace = trace_test(
        conn,
        a.run_key,
        "tc-02",
    )

    b_trace = trace_test(
        conn,
        b.run_key,
        "tc-02",
    )

    assert a_trace.result is CaseOutcome.FAIL
    assert b_trace.result is CaseOutcome.FAIL

    assert a_trace.environment.settings["profile"] == "baseline"
    assert b_trace.environment.settings["profile"] == "lab"

    assert a_trace.environment.run_id == a.run_key
    assert b_trace.environment.run_id == b.run_key

    failed = trace_failed_tests(
        conn,
        b.run_key,
    )

    assert [
        trace.test_case_id
        for trace in failed
    ] == ["tc-02"]

    assert all(
        trace.environment.run_id == b.run_key
        for trace in failed
    )

    with pytest.raises(EnvironmentTraceNotFound):
        trace_test(
            conn,
            a.run_key,
            "tc-not-in-run",
        )

    with pytest.raises(EnvironmentTraceNotFound):
        get_environment_snapshot(
            conn,
            "run-nonexistent",
        )

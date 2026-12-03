"""Database persistence tests (2.4.5): scenario save/load, status transitions, and run records.

Verifies scenario save/load (2.4.3), plan approval and run status transitions,
and run-record persistence (2.4.4) both against an in-memory SQL persistence
harness and against PostgreSQL 17 and 18 (skipped only if PostgreSQL is not
reachable).
"""

import copy
import json
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import psycopg
import pytest

from ocmer.api.schemas.runs import RunDetail, RunSummary
from ocmer.api.schemas.saved_scenarios import ScenarioSummary
from ocmer.api.schemas.scenarios import Scenario
from ocmer.db.approvals import (
    PlanAlreadyDecided,
    PlanNotFound,
    count_plans_by_approval,
    decide_plan,
)
from ocmer.db.run_queries import (
    get_run_detail,
    get_run_statuses,
    list_run_summaries,
    run_exists,
)
from ocmer.db.runs import (
    EVALUATION_RESULTS,
    STALE_KILL_SECONDS,
    InvalidRunTransition,
    PlanNotApproved,
    RunNotFound,
    UnknownTestCase,
    build_test_plan,
    claim_kill,
    create_run,
    create_run_for_scenario,
    finish_kill,
    finish_run,
    mark_run_started,
    record_cleanup,
    record_metrics,
    record_test_result,
    release_kill,
    run_scenario,
)
from ocmer.db.scenarios import (
    ScenarioAlreadyExists,
    UnknownTargetTemplate,
    list_saved_scenarios,
    list_scenarios,
    load_scenario,
    save_scenario,
)
from ocmer.db.setup import prepare_database
from ocmer.services.scenario_validation import ScenarioValidationError

EXAMPLE_PATH = Path(__file__).resolve().parents[2] / "data" / "scenario.example.json"


@pytest.fixture
def example_data():
    return json.loads(EXAMPLE_PATH.read_text(encoding="utf-8"))


class _FakeResult:
    def __init__(self, rows: list[Any]):
        self._rows = list(rows)

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)

    def __iter__(self):
        return iter(self._rows)


class _FakeDictCursor:
    def __init__(self, conn: "_InMemoryPersistenceConn"):
        self._conn = conn
        self._rows: list[dict[str, Any]] = []

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def execute(self, sql: str, params: tuple[Any, ...] = ()):
        self._rows = self._conn.execute_dict(sql, params)
        return self

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def __iter__(self):
        return iter(self._rows)


class _InMemoryPersistenceConn:
    """In-memory relational store supporting the SQL queries in ocmer.db."""

    def __init__(self):
        self.templates = {"linux-basic": "tpl-linux-basic"}
        self.vulnerabilities = {"OCMER-SSH-001": "vuln-ssh-001"}
        self.configs: dict[str, dict[str, Any]] = {}
        self.plans: dict[str, dict[str, Any]] = {}
        self.test_cases: dict[str, dict[str, Any]] = {}
        self.test_steps: list[dict[str, Any]] = []
        self.plan_cases: list[dict[str, Any]] = []
        self.runs: dict[str, dict[str, Any]] = {}
        self.run_results: list[dict[str, Any]] = []
        self._seq = 0
        self._clock = datetime(2026, 11, 7, 12, 0, 0, tzinfo=UTC)

    def _next_id(self, prefix: str) -> str:
        self._seq += 1
        return f"{prefix}-{self._seq:04d}"

    def _now(self) -> datetime:
        self._clock += timedelta(milliseconds=10)
        return self._clock

    def transaction(self):
        return nullcontext()

    def cursor(self, *, row_factory=None):
        assert row_factory is not None
        return _FakeDictCursor(self)

    def age_kill_claim(self, run_key: str, seconds: int) -> None:
        for run in self.runs.values():
            if run["run_key"] == run_key and run["killed_at"] is not None:
                run["killed_at"] = run["killed_at"] - timedelta(seconds=seconds)

    def execute_dict(self, sql: str, params: Any = ()) -> list[dict[str, Any]]:
        q = " ".join(sql.split())
        if "SELECT p.scenario_key AS scenario_id, p.title AS scenario_name" in q:
            # 5.5.5: each scenario's run count, and an optional approval_status filter.
            wanted = params.get("approval_status") if isinstance(params, dict) else None
            items = sorted(
                ((pid, p) for pid, p in self.plans.items() if wanted is None or p["approval_status"] == wanted),
                key=lambda item: (item[1]["created_at"], item[1]["scenario_key"]),
            )
            result = []
            for pid, p in items:
                cfg = self.configs[p["config_id"]]
                tpl_key = next(k for k, v in self.templates.items() if v == cfg["template_id"])
                result.append(
                    {
                        "scenario_id": p["scenario_key"],
                        "scenario_name": p["title"],
                        "target_template": tpl_key,
                        "approval_status": p["approval_status"],
                        "run_count": sum(1 for r in self.runs.values() if r["plan_id"] == pid),
                    }
                )
            return result

        if "FROM ocmer.scenario_executions e JOIN ocmer.test_plans p ON p.plan_id = e.plan_id" in q:
            now = self._now()
            ordered = sorted(
                self.runs.values(),
                key=lambda r: (r["created_at"], r["run_key"]),
                reverse=True,
            )
            if "WHERE e.run_key = %s" in q:
                run_key = params[0]
                ordered = [r for r in ordered if r["run_key"] == run_key]

            rows: list[dict[str, Any]] = []
            for r in ordered:
                plan = self.plans[r["plan_id"]]
                if r["started_at"] is None:
                    duration = None
                elif r["completed_at"] is not None:
                    duration = (r["completed_at"] - r["started_at"]).total_seconds()
                elif r["status"] == "running":
                    duration = (now - r["started_at"]).total_seconds()
                else:
                    duration = None

                base = {
                    "run_id": r["run_key"],
                    "scenario_id": plan["scenario_key"],
                    "scenario_name": r["scenario_title_snapshot"],
                    "target_template": r["template_key_snapshot"],
                    "status": r["status"],
                    "started_at": r["started_at"],
                    "ended_at": r["completed_at"],
                    "duration_seconds": duration,
                }
                if "environment_settings_snapshot AS environment_config" in q:
                    tcs = [
                        {
                            "test_case_id": tr["test_case_key"],
                            "action": tr["action"],
                            "expected_outcome": tr["expected_outcome"],
                            "actual_outcome": tr["actual_outcome"],
                            "result": tr["result"],
                            "duration_seconds": tr["duration_seconds"],
                        }
                        for tr in sorted(
                            (x for x in self.run_results if x["execution_id"] == r["execution_id"]),
                            key=lambda x: x["execution_order"],
                        )
                    ]
                    base.update(
                        {
                            "environment_config": copy.deepcopy(r["environment_settings_snapshot"]),
                            "peak_cpu_percent": r["peak_cpu_percent"],
                            "peak_memory_mb": r["peak_memory_mb"],
                            "cleanup_status": r["cleanup_status"],
                            "cleanup_error": r["cleanup_error"],
                            "killed_by": r["killed_by"],
                            "killed_at": r["killed_at"],
                            "kill_reason": r["kill_reason"],
                            "error_reason": r["error_reason"],
                            "test_cases": tcs,
                        }
                    )
                rows.append(base)
            return rows

        raise AssertionError(f"Unexpected dict query: {q}")

    def execute(self, sql: str, params: Any = ()) -> _FakeResult:
        q = " ".join(sql.split())

        if "SELECT template_id FROM ocmer.target_templates WHERE template_key = %s" in q:
            tpl_id = self.templates.get(params[0])
            return _FakeResult([(tpl_id,)] if tpl_id else [])

        if "SELECT vulnerability_id FROM ocmer.vulnerabilities WHERE vuln_code = %s" in q:
            vuln_id = self.vulnerabilities.get(params[0])
            return _FakeResult([(vuln_id,)] if vuln_id else [])

        if "SELECT plan_id, config_id, scenario_key, approval_status FROM ocmer.test_plans" in q:
            key, title = params
            matches = [
                (pid, p["config_id"], p["scenario_key"], p["approval_status"])
                for pid, p in self.plans.items()
                if p["scenario_key"] == key or p["title"] == title
            ]
            return _FakeResult(matches)

        if "INSERT INTO ocmer.environment_configurations" in q:
            cid = self._next_id("cfg")
            self.configs[cid] = {
                "template_id": params[0],
                "config_name": params[1],
                "settings": json.loads(params[2]),
            }
            return _FakeResult([(cid,)])

        if "UPDATE ocmer.environment_configurations" in q:
            cid = params[3]
            self.configs[cid] = {
                "template_id": params[0],
                "config_name": params[1],
                "settings": json.loads(params[2]),
            }
            return _FakeResult([])

        if "INSERT INTO ocmer.test_plans" in q:
            scenario_key = params[0]
            if any(p["scenario_key"] == scenario_key for p in self.plans.values()):
                raise psycopg.errors.UniqueViolation("duplicate scenario_key")
            pid = self._next_id("plan")
            self.plans[pid] = {
                "plan_id": pid,
                "scenario_key": params[0],
                "config_id": params[1],
                "title": params[2],
                "description": params[3],
                "scenario_format_version": params[4],
                "vulnerability_id": params[5],
                "vulnerability_code": params[6],
                "vulnerability_name": params[7],
                "vulnerability_version": params[8],
                "approval_status": params[9],
                "approval_decided_by": None,
                "approval_decided_at": None,
                "approval_reason": None,
                "created_at": self._now(),
            }
            return _FakeResult([(pid,)])

        if "UPDATE ocmer.test_plans SET title = %s" in q:
            pid = params[8]
            self.plans[pid].update(
                {
                    "title": params[0],
                    "description": params[1],
                    "scenario_format_version": params[2],
                    "vulnerability_id": params[3],
                    "vulnerability_code": params[4],
                    "vulnerability_name": params[5],
                    "vulnerability_version": params[6],
                    "approval_status": params[7],
                    "approval_decided_by": None,
                    "approval_decided_at": None,
                    "approval_reason": None,
                }
            )
            return _FakeResult([])

        if "WITH removed AS ( DELETE FROM ocmer.test_plan_cases" in q:
            pid = params[0]
            removed_ids = {row["test_case_id"] for row in self.plan_cases if row["plan_id"] == pid}
            self.plan_cases = [row for row in self.plan_cases if row["plan_id"] != pid]
            self.test_steps = [row for row in self.test_steps if row["test_case_id"] not in removed_ids]
            for tcid in removed_ids:
                self.test_cases.pop(tcid, None)
            return _FakeResult([])

        if "INSERT INTO ocmer.test_cases" in q:
            tcid = self._next_id("tc")
            self.test_cases[tcid] = {
                "vulnerability_id": params[0],
                "name": params[1],
                "objective": params[2],
                "expected_outcome": "Exploit_Success",
                "expected_outcome_detail": params[3],
            }
            return _FakeResult([(tcid,)])

        if "INSERT INTO ocmer.test_plan_cases" in q:
            self.plan_cases.append(
                {
                    "plan_id": params[0],
                    "test_case_id": params[1],
                    "test_case_key": params[2],
                    "execution_order": params[3],
                }
            )
            return _FakeResult([])

        if "INSERT INTO ocmer.test_steps" in q:
            self.test_steps.append(
                {
                    "step_id": self._next_id("step"),
                    "test_case_id": params[0],
                    "step_number": params[1],
                    "action_type": params[2],
                    "payload_template": params[3],
                    "expected_status_code": params[4],
                    "expected_output": params[5],
                    "timeout_seconds": params[6],
                    "run_in": params[7],
                }
            )
            return _FakeResult([])

        if "SELECT p.plan_id, p.scenario_key, p.scenario_format_version" in q:
            lookup = params[0]
            matches = []
            for pid, p in self.plans.items():
                if p["scenario_key"] == lookup or p["title"] == lookup:
                    cfg = self.configs[p["config_id"]]
                    tpl_key = next(k for k, v in self.templates.items() if v == cfg["template_id"])
                    matches.append(
                        (
                            pid,
                            p["scenario_key"],
                            p["scenario_format_version"],
                            p["title"],
                            p["description"],
                            tpl_key,
                            p["vulnerability_code"],
                            p["vulnerability_name"],
                            p["vulnerability_version"],
                            copy.deepcopy(cfg["settings"]),
                        )
                    )
            matches.sort(key=lambda row: row[1] != lookup)
            return _FakeResult(matches[:1])

        if "SELECT pc.test_case_key, tc.objective, tc.expected_outcome_detail" in q:
            pid = params[0]
            linked = sorted(
                (row for row in self.plan_cases if row["plan_id"] == pid),
                key=lambda row: row["execution_order"],
            )
            return _FakeResult(
                [
                    (
                        row["test_case_key"],
                        self.test_cases[row["test_case_id"]]["objective"],
                        self.test_cases[row["test_case_id"]]["expected_outcome_detail"],
                    )
                    for row in linked
                ]
            )

        if "SELECT pc.test_case_key, ts.action_type, ts.payload_template" in q:
            pid = params[0]
            linked = sorted(
                (row for row in self.plan_cases if row["plan_id"] == pid),
                key=lambda row: row["execution_order"],
            )
            rows = []
            for case_row in linked:
                case_steps = sorted(
                    (s for s in self.test_steps if s["test_case_id"] == case_row["test_case_id"]),
                    key=lambda s: s["step_number"],
                )
                for s in case_steps:
                    rows.append(
                        (
                            case_row["test_case_key"],
                            s["action_type"],
                            s["payload_template"],
                            s["expected_status_code"],
                            s["expected_output"],
                            s["timeout_seconds"],
                            s["run_in"],
                        )
                    )
            return _FakeResult(rows)

        if "SELECT scenario_key FROM ocmer.test_plans ORDER BY created_at" in q:
            ordered = sorted(
                self.plans.values(),
                key=lambda p: (p["created_at"], p["scenario_key"]),
            )
            return _FakeResult([(p["scenario_key"],) for p in ordered])

        if "UPDATE ocmer.test_plans SET approval_status = %s, approval_decided_by = %s" in q:
            decision, decided_by, reason, scenario_id = params
            for p in self.plans.values():
                if p["scenario_key"] == scenario_id and p["approval_status"] == "pending_approval":
                    p["approval_status"] = decision
                    p["approval_decided_by"] = decided_by
                    p["approval_decided_at"] = self._now()
                    p["approval_reason"] = reason
                    return _FakeResult(
                        [
                            (
                                p["approval_status"],
                                p["approval_decided_by"],
                                p["approval_decided_at"],
                                p["approval_reason"],
                            )
                        ]
                    )
            return _FakeResult([])

        if "SELECT approval_status, approval_decided_by, approval_decided_at, approval_reason FROM ocmer.test_plans" in q:
            scenario_id = params[0]
            for p in self.plans.values():
                if p["scenario_key"] == scenario_id:
                    return _FakeResult(
                        [
                            (
                                p["approval_status"],
                                p["approval_decided_by"],
                                p["approval_decided_at"],
                                p["approval_reason"],
                            )
                        ]
                    )
            return _FakeResult([])

        if "SELECT approval_status, count(*) FROM ocmer.test_plans GROUP BY approval_status" in q:
            counts: dict[str, int] = {}
            for p in self.plans.values():
                status = p["approval_status"]
                counts[status] = counts.get(status, 0) + 1
            return _FakeResult(list(counts.items()))

        if "SELECT p.title, t.template_key, c.settings, p.scenario_key, p.approval_status" in q:
            pid = params[0]
            p = self.plans.get(pid)
            if p is None:
                return _FakeResult([])
            cfg = self.configs[p["config_id"]]
            tpl_key = next(k for k, v in self.templates.items() if v == cfg["template_id"])
            return _FakeResult(
                [
                    (
                        p["title"],
                        tpl_key,
                        copy.deepcopy(cfg["settings"]),
                        p["scenario_key"],
                        p["approval_status"],
                    )
                ]
            )

        if "SELECT plan_id FROM ocmer.test_plans WHERE scenario_key = %s" in q:
            scenario_key = params[0]
            for pid, p in self.plans.items():
                if p["scenario_key"] == scenario_key:
                    return _FakeResult([(pid,)])
            return _FakeResult([])

        if "SELECT plan_id, scenario_key FROM ocmer.test_plans WHERE scenario_key = %s OR title = %s" in q:
            lookup = params[0]
            matches = [
                (pid, p["scenario_key"])
                for pid, p in self.plans.items()
                if p["scenario_key"] == lookup or p["title"] == lookup
            ]
            matches.sort(key=lambda item: item[1] != lookup)
            return _FakeResult(matches[:1])

        if "INSERT INTO ocmer.scenario_executions" in q:
            run_key, plan_id, title, tpl_key, settings_json = params
            if any(r["run_key"] == run_key for r in self.runs.values()):
                raise psycopg.errors.UniqueViolation("duplicate run_key")
            exec_id = self._next_id("exec")
            self.runs[exec_id] = {
                "execution_id": exec_id,
                "run_key": run_key,
                "plan_id": plan_id,
                "status": "pending",
                "scenario_title_snapshot": title,
                "template_key_snapshot": tpl_key,
                "environment_settings_snapshot": json.loads(settings_json),
                "created_at": self._now(),
                "started_at": None,
                "completed_at": None,
                "peak_cpu_percent": None,
                "peak_memory_mb": None,
                "cleanup_status": None,
                "cleanup_error": None,
                "killed_by": None,
                "killed_at": None,
                "kill_reason": None,
                "error_reason": None,
            }
            return _FakeResult([(exec_id, "pending")])

        # 4.5.1: build_test_plan saves the resolved profile and replicas in the pending run's
        # snapshot before provisioning (record_provisioning_settings).
        if "SET environment_settings_snapshot = environment_settings_snapshot || %s::jsonb" in q:
            settings_json, run_key = params
            for r in self.runs.values():
                if r["run_key"] == run_key and r["status"] == "pending" and r["killed_at"] is None:
                    r["environment_settings_snapshot"] = {
                        **r["environment_settings_snapshot"],
                        **json.loads(settings_json),
                    }
                    return _FakeResult([(run_key,)])
            return _FakeResult([])

        if "INSERT INTO ocmer.execution_test_results" in q:
            exec_id, plan_id = params
            linked = sorted(
                (row for row in self.plan_cases if row["plan_id"] == plan_id),
                key=lambda row: row["execution_order"],
            )
            for row in linked:
                tc = self.test_cases[row["test_case_id"]]
                self.run_results.append(
                    {
                        "execution_id": exec_id,
                        "test_case_key": row["test_case_key"],
                        "execution_order": row["execution_order"],
                        "action": tc["objective"],
                        "expected_outcome": tc["expected_outcome_detail"] or tc["expected_outcome"],
                        "actual_outcome": None,
                        "result": "pending",
                        "duration_seconds": None,
                    }
                )
            return _FakeResult([])

        if "UPDATE ocmer.scenario_executions SET status = 'running', started_at = now()" in q:
            run_key = params[0]
            for r in self.runs.values():
                if r["run_key"] == run_key and r["status"] == "pending" and r["killed_at"] is None:
                    r["status"] = "running"
                    r["started_at"] = self._now()
                    return _FakeResult([(run_key,)])
            return _FakeResult([])

        if "UPDATE ocmer.scenario_executions SET status = %(status)s" in q:
            status = params["status"]
            killed = params["killed"]
            killed_by = params["killed_by"]
            kill_reason = params["kill_reason"]
            run_key = params["run_key"]
            now = self._now()
            for r in self.runs.values():
                if (
                    r["run_key"] == run_key
                    and r["status"] in ("pending", "running")
                    and (killed or r["killed_at"] is None)
                ):
                    r["status"] = status
                    r["completed_at"] = r["completed_at"] or now
                    r["error_reason"] = params["error_reason"]
                    if killed:
                        r["killed_by"] = r["killed_by"] or killed_by
                        r["killed_at"] = r["killed_at"] or now
                        r["kill_reason"] = r["kill_reason"] or kill_reason
                    return _FakeResult([(r["execution_id"],)])
            return _FakeResult([])

        if "UPDATE ocmer.execution_test_results SET result = 'not_run'" in q:
            exec_id = params[0]
            for tr in self.run_results:
                if tr["execution_id"] == exec_id and tr["result"] == "pending":
                    tr["result"] = "not_run"
            return _FakeResult([])

        if "UPDATE ocmer.scenario_executions SET killed_by = %s, killed_at = clock_timestamp()" in q:
            killed_by, kill_reason, run_key, stale_secs = params
            now = self._now()
            for r in self.runs.values():
                if r["run_key"] == run_key and r["status"] in ("pending", "running"):
                    if r["killed_at"] is None or r["killed_at"] < now - timedelta(seconds=stale_secs):
                        r["killed_by"] = killed_by
                        r["killed_at"] = now
                        r["kill_reason"] = kill_reason
                        return _FakeResult(
                            [(r["status"], r["killed_by"], r["killed_at"], r["kill_reason"])]
                        )
            return _FakeResult([])

        if "SELECT status, killed_by, killed_at, kill_reason FROM ocmer.scenario_executions WHERE run_key = %s" in q:
            run_key = params[0]
            for r in self.runs.values():
                if r["run_key"] == run_key:
                    return _FakeResult(
                        [(r["status"], r["killed_by"], r["killed_at"], r["kill_reason"])]
                    )
            return _FakeResult([])

        if "UPDATE ocmer.scenario_executions SET killed_by = NULL, killed_at = NULL, kill_reason = NULL" in q:
            run_key, claimed_at = params
            for r in self.runs.values():
                if (
                    r["run_key"] == run_key
                    and r["status"] in ("pending", "running")
                    and r["killed_at"] == claimed_at
                ):
                    r["killed_by"] = None
                    r["killed_at"] = None
                    r["kill_reason"] = None
            return _FakeResult([])

        if (
            "UPDATE ocmer.execution_test_results r SET result = %s, actual_outcome = %s, duration_seconds = %s, "
            "step_results = %s" in q
        ):
            result, actual_outcome, duration_seconds, step_results, run_key, test_case_id = params
            for r in self.runs.values():
                # No results while a kill is in progress (5.14.3).
                if r["run_key"] == run_key and r["status"] == "running" and r["killed_at"] is None:
                    for tr in self.run_results:
                        if tr["execution_id"] == r["execution_id"] and tr["test_case_key"] == test_case_id:
                            tr["result"] = result
                            tr["actual_outcome"] = actual_outcome
                            tr["duration_seconds"] = duration_seconds
                            # Each step's result (2.6.4), as the Jsonb wrapper's value.
                            tr["step_results"] = getattr(step_results, "obj", step_results)
                            return _FakeResult([(test_case_id,)])
            return _FakeResult([])

        if "SELECT status FROM ocmer.scenario_executions WHERE run_key = %s" in q:
            run_key = params[0]
            for r in self.runs.values():
                if r["run_key"] == run_key:
                    return _FakeResult([(r["status"],)])
            return _FakeResult([])

        if "SET peak_cpu_percent = GREATEST(peak_cpu_percent, %s)" in q:
            cpu, mem, run_key = params
            for r in self.runs.values():
                if r["run_key"] == run_key:
                    if cpu is not None and (r["peak_cpu_percent"] is None or cpu > r["peak_cpu_percent"]):
                        r["peak_cpu_percent"] = cpu
                    if mem is not None and (r["peak_memory_mb"] is None or mem > r["peak_memory_mb"]):
                        r["peak_memory_mb"] = mem
                    return _FakeResult([(run_key,)])
            return _FakeResult([])

        if "UPDATE ocmer.scenario_executions SET cleanup_status = %s, cleanup_error = %s" in q:
            status, error, run_key = params
            for r in self.runs.values():
                if r["run_key"] == run_key:
                    r["cleanup_status"] = status
                    r["cleanup_error"] = error
                    return _FakeResult([(run_key,)])
            return _FakeResult([])

        if "SELECT run_key, status FROM ocmer.scenario_executions WHERE run_key = ANY(%s)" in q:
            run_ids = set(params[0])
            return _FakeResult(
                [(r["run_key"], r["status"]) for r in self.runs.values() if r["run_key"] in run_ids]
            )

        if "SELECT 1 FROM ocmer.scenario_executions WHERE run_key = %s" in q:
            run_key = params[0]
            return _FakeResult([(1,)] if any(r["run_key"] == run_key for r in self.runs.values()) else [])

        raise AssertionError(f"Unexpected query: {q}")


def test_persistence_scenario_save_load_and_list_cases(example_data):
    db = _InMemoryPersistenceConn()
    original = Scenario.model_validate(example_data)

    plan_id = save_scenario(db, original)  # type: ignore[arg-type]
    assert plan_id
    assert load_scenario(db, original.scenario_id) == original  # type: ignore[arg-type]
    assert load_scenario(db, original.scenario_name) == original  # type: ignore[arg-type]
    assert load_scenario(db, "scn-missing") is None  # type: ignore[arg-type]

    # Optional fields (description and vulnerability.id) round-trip when omitted.
    minimal_data = copy.deepcopy(example_data)
    minimal_data["scenario_id"] = "scn-minimal-persist"
    minimal_data["scenario_name"] = "Minimal Persistence Scenario"
    minimal_data.pop("description", None)
    minimal_data["vulnerability"].pop("id", None)
    minimal = Scenario.model_validate(minimal_data)

    save_scenario(db, minimal, approval_status="pending_approval")  # type: ignore[arg-type]
    loaded_minimal = load_scenario(db, minimal.scenario_id)  # type: ignore[arg-type]
    assert loaded_minimal == minimal
    assert loaded_minimal.model_dump(exclude_none=True) == minimal_data

    assert list_scenarios(db) == [original, minimal]  # type: ignore[arg-type]
    assert list_saved_scenarios(db) == [  # type: ignore[arg-type]
        ScenarioSummary(
            scenario_id=original.scenario_id,
            scenario_name=original.scenario_name,
            target_template=original.target_template,
            approval_status="approved",
            run_count=0,
        ),
        ScenarioSummary(
            scenario_id=minimal.scenario_id,
            scenario_name=minimal.scenario_name,
            target_template=minimal.target_template,
            approval_status="pending_approval",
            run_count=0,
        ),
    ]

    # Scenarios whose test cases carry CLI_COMMAND steps and pass checks round-trip and update in place (2.6.1).
    stepped_data = copy.deepcopy(example_data)
    stepped_data["scenario_id"] = "scn-stepped-persist"
    stepped_data["scenario_name"] = "Stepped Persistence Scenario"
    stepped_data["test_cases"][0]["steps"] = [
        {
            "action_type": "CLI_COMMAND",
            "command": "sshd -T | grep -i '^passwordauthentication'",
            "expected_exit_code": 0,
            "expected_output": "passwordauthentication no",
            "timeout_seconds": 10,
        },
        {
            "action_type": "CLI_COMMAND",
            "command": "test -f /etc/ocmer/config/target.conf",
            "expected_exit_code": 0,
        },
    ]
    stepped = Scenario.model_validate(stepped_data)
    save_scenario(db, stepped)  # type: ignore[arg-type]
    loaded_stepped = load_scenario(db, stepped.scenario_id)  # type: ignore[arg-type]
    assert loaded_stepped == stepped
    assert loaded_stepped.model_dump(exclude_none=True) == stepped_data

    # Updating the stepped scenario replaces old steps without leaving orphan rows behind.
    stepped_updated = copy.deepcopy(stepped_data)
    stepped_updated["test_cases"][0]["steps"] = [
        {
            "action_type": "CLI_COMMAND",
            "command": "grep -i '^profile=' /etc/ocmer/config/target.conf",
            "expected_exit_code": 0,
            "expected_output": "profile=baseline",
        }
    ]
    save_scenario(db, stepped_updated, update_existing=True)  # type: ignore[arg-type]
    assert len(db.test_steps) == 1
    assert load_scenario(db, stepped.scenario_id).model_dump(exclude_none=True) == stepped_updated  # type: ignore[arg-type]


def test_persistence_scenario_in_place_update_and_duplicate_rejection_cases(example_data):
    db = _InMemoryPersistenceConn()
    original = Scenario.model_validate(example_data)
    first_plan_id = save_scenario(db, original)  # type: ignore[arg-type]

    # Duplicate save without update_existing is rejected.
    with pytest.raises(ScenarioAlreadyExists):
        save_scenario(db, original)  # type: ignore[arg-type]

    # Another scenario_id reusing an existing scenario_name is rejected even with update_existing=True.
    name_collision = {**copy.deepcopy(example_data), "scenario_id": "scn-collision"}
    for allow_update in (False, True):
        with pytest.raises(ScenarioAlreadyExists, match="already used by"):
            save_scenario(db, name_collision, update_existing=allow_update)  # type: ignore[arg-type]

    # Unknown target template is rejected before any rows are written.
    bad_template = {**copy.deepcopy(example_data), "scenario_id": "scn-bad-tpl", "target_template": "unknown-tpl"}
    with pytest.raises(UnknownTargetTemplate):
        save_scenario(db, bad_template)  # type: ignore[arg-type]

    # Updating with update_existing=True replaces configuration and test cases in place.
    updated_data = copy.deepcopy(example_data)
    updated_data["description"] = "Updated in place for persistence check."
    updated_data["environment_config"] = {"os_version": "ubuntu-24.04", "ssh_password_auth": "no"}
    updated_data["test_cases"] = [
        {
            "test_case_id": "tc-01",
            "action": "Check PasswordAuthentication no in /etc/ssh/sshd_config",
            "expected_outcome": "PasswordAuthentication is set to no",
        }
    ]
    updated = Scenario.model_validate(updated_data)
    second_plan_id = save_scenario(db, updated, update_existing=True)  # type: ignore[arg-type]

    assert second_plan_id == first_plan_id
    assert len(db.plans) == 1
    assert len(db.configs) == 1
    assert len(db.test_cases) == 1
    assert load_scenario(db, updated.scenario_id) == updated  # type: ignore[arg-type]


def test_persistence_plan_approval_status_and_reapproval_cases(example_data):
    db = _InMemoryPersistenceConn()
    assert count_plans_by_approval(db) == {"approved": 0, "pending_approval": 0, "rejected": 0}  # type: ignore[arg-type]

    draft_id = example_data["scenario_id"]
    plan_id = save_scenario(db, example_data, approval_status="pending_approval")  # type: ignore[arg-type]
    assert count_plans_by_approval(db) == {"approved": 0, "pending_approval": 1, "rejected": 0}  # type: ignore[arg-type]

    # Unapproved draft cannot be run.
    with pytest.raises(PlanNotApproved, match="waiting for approval"):
        create_run(db, plan_id)  # type: ignore[arg-type]

    # Approving the draft records the decision and allows runs.
    decision = decide_plan(db, draft_id, "approved", "reviewer", "Approved after review")  # type: ignore[arg-type]
    assert decision.decided is True
    assert decision.approval_status == "approved"
    assert decision.decided_by == "reviewer"
    assert decision.reason == "Approved after review"
    assert decision.decided_at is not None

    # Repeating the same decision is idempotent; reversing it raises PlanAlreadyDecided.
    repeat = decide_plan(db, draft_id, "approved", "other-user")  # type: ignore[arg-type]
    assert repeat.decided is False
    assert repeat.decided_by == "reviewer"
    with pytest.raises(PlanAlreadyDecided):
        decide_plan(db, draft_id, "rejected", "other-user", "Cannot reverse")  # type: ignore[arg-type]

    # Updating an approved plan as an AI draft resets it to pending_approval and clears the old decision.
    edited = {**copy.deepcopy(example_data), "description": "AI revised draft"}
    save_scenario(db, edited, approval_status="pending_approval", update_existing=True)  # type: ignore[arg-type]
    assert count_plans_by_approval(db) == {"approved": 0, "pending_approval": 1, "rejected": 0}  # type: ignore[arg-type]
    with pytest.raises(PlanNotApproved):
        create_run(db, plan_id)  # type: ignore[arg-type]

    # Rejecting a plan requires a reason, blocks execution, and prevents future edits.
    with pytest.raises(ValueError, match="needs a reason"):
        decide_plan(db, draft_id, "rejected", "reviewer")  # type: ignore[arg-type]
    rejected = decide_plan(db, draft_id, "rejected", "reviewer", "Out of scope")  # type: ignore[arg-type]
    assert rejected.approval_status == "rejected"
    assert count_plans_by_approval(db) == {"approved": 0, "pending_approval": 0, "rejected": 1}  # type: ignore[arg-type]
    with pytest.raises(PlanNotApproved, match="rejected"):
        create_run(db, plan_id)  # type: ignore[arg-type]
    with pytest.raises(PlanAlreadyDecided):
        save_scenario(db, edited, update_existing=True)  # type: ignore[arg-type]
    with pytest.raises(PlanNotFound):
        decide_plan(db, "scn-nonexistent", "approved", "reviewer")  # type: ignore[arg-type]


def test_persistence_run_record_creation_and_snapshot_isolation_cases(example_data):
    db = _InMemoryPersistenceConn()

    # Invalid scenario raises ScenarioValidationError before touching the database.
    invalid = copy.deepcopy(example_data)
    del invalid["vulnerability"]
    with pytest.raises(ScenarioValidationError):
        create_run_for_scenario(db, invalid)  # type: ignore[arg-type]
    assert len(db.plans) == 0
    assert len(db.runs) == 0

    # create_run_for_scenario saves the scenario on first run and reuses the plan on subsequent runs.
    run1 = create_run_for_scenario(db, example_data, run_key="run-0001")  # type: ignore[arg-type]
    run2 = create_run_for_scenario(db, example_data, run_key="run-0002")  # type: ignore[arg-type]
    assert run1.status == "pending"
    assert run2.status == "pending"
    assert len(db.plans) == 1
    assert run_exists(db, "run-0001") is True  # type: ignore[arg-type]
    assert run_exists(db, "run-9999") is False  # type: ignore[arg-type]

    # Updating the saved scenario afterwards does not alter the snapshot or test cases on existing runs.
    modified = copy.deepcopy(example_data)
    modified["scenario_name"] = "Renamed Scenario Title"
    modified["environment_config"] = {"os_version": "ubuntu-24.04", "ssh_password_auth": "no"}
    modified["test_cases"][0]["action"] = "Modified action after run creation"
    save_scenario(db, modified, update_existing=True)  # type: ignore[arg-type]

    detail1 = get_run_detail(db, "run-0001")  # type: ignore[arg-type]
    assert detail1 is not None
    assert detail1.scenario_name == example_data["scenario_name"]
    assert detail1.environment_config == example_data["environment_config"]
    assert [tc.action for tc in detail1.test_cases] == [
        tc["action"] for tc in example_data["test_cases"]
    ]
    assert [tc.result for tc in detail1.test_cases] == ["pending", "pending"]


def test_persistence_run_status_transitions_and_test_result_cases(example_data):
    db = _InMemoryPersistenceConn()
    plan_id = save_scenario(db, example_data)  # type: ignore[arg-type]
    test_plan = build_test_plan(db, example_data["scenario_id"], run_key="run-0001", profile="lab", replicas=2)  # type: ignore[arg-type]
    assert test_plan.plan_id == plan_id
    assert test_plan.status == "pending"
    assert test_plan.profile == "lab"
    assert test_plan.replicas == 2
    # The resolved settings are saved on the run before provisioning (4.5.1).
    snapshot = next(r for r in db.runs.values() if r["run_key"] == "run-0001")["environment_settings_snapshot"]
    assert (snapshot["profile"], snapshot["replicas"]) == ("lab", "2")

    # Test case results cannot be recorded while the run is still pending.
    with pytest.raises(InvalidRunTransition):
        record_test_result(db, "run-0001", "tc-01", "pass")  # type: ignore[arg-type]

    # Transition pending -> running.
    mark_run_started(db, "run-0001")  # type: ignore[arg-type]
    assert get_run_statuses(db, ["run-0001"]) == {"run-0001": "running"}  # type: ignore[arg-type]
    with pytest.raises(InvalidRunTransition):
        mark_run_started(db, "run-0001")  # type: ignore[arg-type]

    # Record test results, including retry replacement and unknown test case handling.
    record_test_result(
        db,  # type: ignore[arg-type]
        "run-0001",
        "tc-01",
        EVALUATION_RESULTS["INTERRUPTED"],
        actual_outcome="Interrupted once",
        duration_seconds=0.5,
    )
    record_test_result(
        db,  # type: ignore[arg-type]
        "run-0001",
        "tc-01",
        EVALUATION_RESULTS["PASS"],
        actual_outcome="PasswordAuthentication yes confirmed",
        duration_seconds=1.25,
    )
    with pytest.raises(UnknownTestCase):
        record_test_result(db, "run-0001", "tc-99", "pass")  # type: ignore[arg-type]

    # Finishing the run marks remaining pending test cases as not_run and locks further changes.
    finish_run(db, "run-0001", "passed")  # type: ignore[arg-type]
    with pytest.raises(InvalidRunTransition):
        finish_run(db, "run-0001", "failed")  # type: ignore[arg-type]
    with pytest.raises(InvalidRunTransition):
        record_test_result(db, "run-0001", "tc-02", "pass")  # type: ignore[arg-type]

    detail = get_run_detail(db, "run-0001")  # type: ignore[arg-type]
    assert detail is not None
    assert detail.status == "passed"
    assert detail.started_at is not None
    assert detail.ended_at is not None
    assert detail.duration_seconds is not None and detail.duration_seconds >= 0
    assert [(tc.test_case_id, tc.result, tc.actual_outcome, tc.duration_seconds) for tc in detail.test_cases] == [
        ("tc-01", "pass", "PasswordAuthentication yes confirmed", 1.25),
        ("tc-02", "not_run", None, None),
    ]


def test_persistence_kill_switch_metrics_and_cleanup_status_cases(example_data):
    db = _InMemoryPersistenceConn()
    plan_id = save_scenario(db, example_data)  # type: ignore[arg-type]
    create_run(db, plan_id, run_key="run-kill-01")  # type: ignore[arg-type]
    mark_run_started(db, "run-kill-01")  # type: ignore[arg-type]

    # Claiming a kill blocks normal completion, returns claimed=False on duplicate claim, and can be released.
    claim1 = claim_kill(db, "run-kill-01", "operator", "Investigating target")  # type: ignore[arg-type]
    assert claim1.claimed is True
    dup_claim = claim_kill(db, "run-kill-01", "other", "Duplicate request")  # type: ignore[arg-type]
    assert dup_claim.claimed is False
    assert dup_claim.killed_by == "operator"

    with pytest.raises(InvalidRunTransition):
        finish_run(db, "run-kill-01", "passed")  # type: ignore[arg-type]
    # Nor can a test case result be recorded while the kill is in progress (5.14.3).
    with pytest.raises(InvalidRunTransition, match="is being killed"):
        record_test_result(db, "run-kill-01", "tc-01", "pass")  # type: ignore[arg-type]

    release_kill(db, "run-kill-01", claim1)  # type: ignore[arg-type]

    # Re-claiming after release and aging past STALE_KILL_SECONDS allows takeover and finish_kill.
    claim2 = claim_kill(db, "run-kill-01", "operator", "First timeout")  # type: ignore[arg-type]
    db.age_kill_claim("run-kill-01", STALE_KILL_SECONDS + 5)
    takeover = claim_kill(db, "run-kill-01", "supervisor", "Stale claim takeover")  # type: ignore[arg-type]
    assert takeover.claimed is True

    finished_claim = finish_kill(
        db,  # type: ignore[arg-type]
        "run-kill-01",
        takeover,
        "failed",
        "Network ocmer-run-kill-01-network still present",
    )
    assert finished_claim.status == "killed"
    assert finished_claim.killed_by == "supervisor"

    # Peak metrics only increase (GREATEST semantics), and cleanup status can be updated after retry.
    record_metrics(db, "run-kill-01", peak_cpu_percent=160.0, peak_memory_mb=320.0)  # type: ignore[arg-type]
    record_metrics(db, "run-kill-01", peak_cpu_percent=95.0, peak_memory_mb=512.0)  # type: ignore[arg-type]
    record_cleanup(db, "run-kill-01", "verified")  # type: ignore[arg-type]

    detail = get_run_detail(db, "run-kill-01")  # type: ignore[arg-type]
    assert detail is not None
    assert detail.status == "killed"
    assert detail.killed_by == "supervisor"
    assert detail.kill_reason == "Stale claim takeover"
    assert detail.peak_cpu_percent == 160.0
    assert detail.peak_memory_mb == 512.0
    assert detail.cleanup_status == "verified"
    assert detail.cleanup_error is None
    assert [tc.result for tc in detail.test_cases] == ["not_run", "not_run"]


def test_postgres_persistence_scenario_save_load_and_status_workflow(conn, example_data):
    """Verify scenario save/load, in-place updates, and approval status persistence on PostgreSQL 17 and 18."""
    original = Scenario.model_validate(example_data)
    plan_id = save_scenario(conn, original)
    assert load_scenario(conn, original.scenario_id) == original
    assert load_scenario(conn, original.scenario_name) == original

    draft_data = {
        **copy.deepcopy(example_data),
        "scenario_id": "scn-pg-draft",
        "scenario_name": "PostgreSQL Draft Scenario",
    }
    draft_plan_id = save_scenario(conn, draft_data, approval_status="pending_approval")
    assert count_plans_by_approval(conn) == {"approved": 1, "pending_approval": 1, "rejected": 0}

    with pytest.raises(PlanNotApproved):
        create_run(conn, draft_plan_id, run_key="run-pg-blocked")

    decision = decide_plan(conn, "scn-pg-draft", "approved", "reviewer", "Approved for persistence test")
    assert decision.decided is True
    assert decision.approval_status == "approved"
    assert count_plans_by_approval(conn) == {"approved": 2, "pending_approval": 0, "rejected": 0}

    # Updating the original scenario in place preserves its plan_id and updates its fields.
    updated_data = {
        **copy.deepcopy(example_data),
        "description": "Updated description in PostgreSQL",
    }
    assert save_scenario(conn, updated_data, update_existing=True) == plan_id
    loaded_updated = load_scenario(conn, original.scenario_id)
    assert loaded_updated is not None
    assert loaded_updated.description == "Updated description in PostgreSQL"


def test_postgres_persistence_run_record_and_status_lifecycle(conn, example_data):
    """Verify run-record creation, status transitions, test results, metrics, and cleanup on PostgreSQL 17 and 18."""
    class _StubLifecycle:
        def create(
            self,
            range_id: str,
            profile: str = "baseline",
            replicas: int = 1,
            tool_image: str | None = None,
            target_type: str = "linux-basic",
        ):
            return {"range_id": range_id, "status": "created", "profile": profile, "replicas": replicas}

        def start(self, range_id: str):
            return {"range_id": range_id, "status": "running"}

    save_scenario(conn, example_data)
    test_plan, env = run_scenario(
        conn,
        example_data["scenario_id"],
        lifecycle=_StubLifecycle(),  # type: ignore[arg-type]
        run_key="run-pg-lifecycle-01",
        replicas=2,
        start=True,
    )
    assert test_plan.status == "pending"
    assert env["status"] == "running"

    mark_run_started(conn, test_plan.run_key)
    record_test_result(
        conn,
        test_plan.run_key,
        "tc-01",
        "pass",
        actual_outcome="PasswordAuthentication yes is set",
        duration_seconds=1.1,
    )
    record_metrics(conn, test_plan.run_key, peak_cpu_percent=140.0, peak_memory_mb=300.0)
    finish_run(conn, test_plan.run_key, "passed")
    record_cleanup(conn, test_plan.run_key, "verified")

    detail = get_run_detail(conn, test_plan.run_key)
    assert isinstance(detail, RunDetail)
    assert detail.status == "passed"
    assert detail.peak_cpu_percent == 140.0
    assert detail.peak_memory_mb == 300.0
    assert detail.cleanup_status == "verified"
    assert [(tc.test_case_id, tc.result) for tc in detail.test_cases] == [
        ("tc-01", "pass"),
        ("tc-02", "not_run"),
    ]

    summaries = list_run_summaries(conn)
    assert len(summaries) == 1
    assert isinstance(summaries[0], RunSummary)
    assert summaries[0].run_id == "run-pg-lifecycle-01"
    assert summaries[0].status == "passed"


def test_postgres_persistence_survives_across_connections(empty_database_url, example_data):
    """Verify saved scenarios, approval decisions, run records, and status changes persist across connections."""
    prepare_database(empty_database_url)

    with psycopg.connect(empty_database_url) as conn1:
        save_scenario(conn1, example_data, approval_status="pending_approval")
        decide_plan(conn1, example_data["scenario_id"], "approved", "operator", "Approved")
        create_run_for_scenario(conn1, example_data, run_key="run-conn-01")
        create_run_for_scenario(conn1, example_data, run_key="run-conn-02")

    with psycopg.connect(empty_database_url) as conn2:
        assert load_scenario(conn2, example_data["scenario_id"]) == Scenario.model_validate(example_data)
        summaries = list_saved_scenarios(conn2)
        assert len(summaries) == 1
        assert summaries[0].approval_status == "approved"
        assert summaries[0].run_count == 2
        assert run_exists(conn2, "run-conn-01") is True
        assert get_run_statuses(conn2, ["run-conn-01", "run-conn-02"]) == {
            "run-conn-01": "pending",
            "run-conn-02": "pending",
        }
        mark_run_started(conn2, "run-conn-01")
        claim = claim_kill(conn2, "run-conn-01", "operator", "Manual stop")
        finish_kill(conn2, "run-conn-01", claim, "verified")

    with psycopg.connect(empty_database_url) as conn3:
        detail = get_run_detail(conn3, "run-conn-01")
        assert detail is not None
        assert detail.status == "killed"
        assert detail.killed_by == "operator"
        assert detail.kill_reason == "Manual stop"
        assert detail.cleanup_status == "verified"
        assert [tc.result for tc in detail.test_cases] == ["not_run", "not_run"]

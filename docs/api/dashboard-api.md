# Dashboard API contract (task 5.1.1)

Draft contract between the FastAPI backend and the Vue dashboard. The source of truth is
`backend/src/ocmer/api/schemas/runs.py`; [`openapi.json`](openapi.json) is generated from it and
covers only the dashboard endpoints below. Run the API and open <http://127.0.0.1:8000/docs> to
see every endpoint in the backend, including these, with example requests and responses.

## What a run is

A **run** is one execution of an approved scenario against a target environment, and it is
what the dashboard lists, opens, compares and kills. Starting an approved scenario from the
Scenario Builder creates a run record (`pending`). The Testing Center provisions an isolated
environment from the target template and executes the scenario's test cases (`running`). The
Evaluation Framework records a result for each test case and for the run (`passed` or
`failed`), and the Testing Center tears the environment down and verifies the cleanup. An
operator can stop a pending or running run with the Kill Switch (`killed`); a system failure
ends it with `error`. Running the same scenario again creates a new run. The model docstring
in `schemas/runs.py` explains this in more detail.

Each run has its own environment: a range in the target environment lifecycle (1.2,
`services/range_lifecycle.py`) whose `range_id` is the run's `run_id`. Run `run-0007` uses
Compose project `ocmer-run-0007` and network `ocmer-run-0007-network`, so the lifecycle log,
the cleanup check (1.4) and the dashboard all name the run the same way. Run IDs therefore
follow the lifecycle's range ID rule: lowercase letters, digits, `-` and `_`, starting with a
letter or digit. Killing a run tears its environment down with the lifecycle's `destroy`,
which force-removes the containers, so the run ends within 5.4.1's 10 seconds; `stop` can
wait 10 seconds for the targets to shut down. The teardown result becomes the run's cleanup
fields: `verified` when nothing is left (including a pending run killed before its
environment was created), or `failed` with `cleanup_error` listing what remains.

## Endpoints

| Method | Path | Success | Errors | Implemented in |
|---|---|---|---|---|
| GET | `/api/runs` | 200 array of `RunSummary`, newest first | 503 | 5.2.1 |
| GET | `/api/runs/{run_id}` | 200 `RunDetail` | 404, 503 | 5.3.1 |
| GET | `/api/runs/{run_id}/events` | 200 array of `AttackerEvent`, oldest first | 404, 503 | 5.3.2 |
| POST | `/api/runs/{run_id}/kill` | 202 `KillResponse` | 404, 409 if not pending or running, 422, 502, 503 | 5.4.1 |

Errors use FastAPI's `{"detail": "..."}` shape. An endpoint that uses the database answers **503**
with `{"detail": "The database is not reachable."}` when PostgreSQL can't be reached; the text
never names the database host or user.

## Decisions for review

**Run status** (`RunStatus`): `pending`, `running`, `passed`, `failed`, `killed`, `error`.
`pending` and `running` are active and can be killed. A finished run gets the first status that
applies, in this order: `killed`, `error`, `failed`, `passed`. A run is `passed` only if it has
at least one test case and every test case passed, so missing results never count as success.
The database may store the lifecycle state (2.4) and the evaluation result (4.1) separately; the
API combines them into this one field.
*Jacob (2.4.2): please use these values for the run table's status column, or propose changes here.*

**Runs list order.** `GET /api/runs` returns runs newest first by when the run record was created,
not by start time, so a run that is still `pending` (no start time yet) is at the top of the list
instead of the bottom. Runs created at the same moment are ordered by run ID, highest first.
`duration_seconds` is measured by the database: a run with an end time is measured to it, a
`running` run is measured to now, and a run that never started has none, even if it ended (for
example, one killed while pending).

**Test case result** (`TestCaseOutcome`): `pending`, `pass`, `fail`, `not_run`, `error`.
`RunDetail.test_cases` lists every test case in the run's scenario, in scenario order, from the
moment the run is created. While the run is pending or running, test cases that haven't executed
yet are `pending`. Once the run finishes, none are `pending`: a test case that never ran (for
example, because the run was killed) is `not_run`, and one that did not complete is `not_run` or
`error`, never `pass`. Each result repeats the test case's `test_case_id`, `action` and
`expected_outcome` from the scenario file (2.1.2).
*Sean (4.1.1): please confirm these match the evaluation result schema.*

**Environment settings.** `RunDetail.environment_config` holds the configuration values the target
template was started with for that run (1.1.6), as a flat string-to-string map. Two runs of the
same template can differ here, which is what failure traceability (4.5) and run comparison (5.8)
need to show which environment change broke a test. For now it holds the scenario's requested
`environment_config`, copied onto the run when the run is created; once 4.5.1 captures the values
the environment actually started with, it should write them to the same place (the run's
`environment_settings_snapshot`), as text.
*Josh (1.1.6): please confirm target configuration can be expressed as key-value pairs.*

**IDs**: `run_id`, `scenario_id` and `test_case_id` are strings. `test_case_id` is the stable ID
from the scenario file (2.1.2).

**Times** are UTC ISO 8601. Durations are seconds.

**Flat responses.** Lists are plain JSON arrays, and a run's measurements, cleanup result and
kill record are fields on `RunDetail` rather than nested objects. The only nesting is
`RunDetail.test_cases`, since a run has many test cases.

**Measurements** use Docker's own numbers (`docker stats`). `peak_cpu_percent` is percent of one
CPU core, added up across the run's containers at each sample, and the highest total during the
run, so it can exceed 100: 200 means two full cores. `peak_memory_mb` is the highest combined
memory use, in MB. Both are 0 or more.
*Jacob (2.1.4): the run table's 0–100 check on `peak_cpu_percent` should be "0 or more".*

**Missing data is `null`, not `0`.** `peak_cpu_percent`, `peak_memory_mb` and `cleanup_status`
are null when they were not recorded, so the dashboard can show "Not recorded".
`killed_by`, `killed_at` and `kill_reason` are null unless the run was killed or is being killed.
The kill endpoint saves them before it tears the environment down, so a `pending` or `running`
run has them for the few seconds a kill takes. If the environment can't be reached, they're
cleared again.

**Killing a run.** `POST .../kill` answers once the run is killed: its environment is torn down,
its status is `killed` with `killed_by`, `killed_at` (when the kill was requested) and
`kill_reason`, test cases that hadn't run are `not_run`, and the cleanup fields hold the teardown
result. That normally takes a few seconds, within 5.4.1's 10. A second request while the first
is still tearing the run down gets 202 with the first request's record and the run's current
status (`pending` or `running`), and doesn't tear it down again. A finished run gets 409. If the
environment can't be reached (for example, Docker isn't running), nothing is recorded, the run
stays active and the answer is **502**, so the operator can try again. `requested_by` defaults to
`operator` until the system has user accounts, and spaces at either end of `reason` and
`requested_by` are removed. The teardown is `tear_down_run` in
`backend/src/ocmer/services/kill_switch.py`, which for now only calls `destroy`; the kill switch
(1.5) replaces it with the full stop.

**Attacker events** come from the run's JSON Lines log (4.4). Each event has `timestamp`,
`run_id`, optional `test_case_id`, `action` and optional `detail`. See
[Writing a run's attacker events](#writing-a-runs-attacker-events) for the file.

## Recording a run's results

`GET /api/runs/{run_id}` reads everything from the run record in PostgreSQL. The Testing Center
and the Evaluation Framework (Epic 4) save to it with these functions in
`backend/src/ocmer/db/runs.py`, which take this contract's values:

| When | Function | Shown in `RunDetail` as |
|---|---|---|
| The environment is up | `mark_run_started(conn, run_id)` | `status` `running`, `started_at` |
| A test case finishes | `record_test_result(conn, run_id, test_case_id, result, actual_outcome=..., duration_seconds=...)` | `test_cases[]` |
| Resource use is measured | `record_metrics(conn, run_id, peak_cpu_percent=..., peak_memory_mb=...)` | `peak_cpu_percent`, `peak_memory_mb` |
| The run ends | `finish_run(conn, run_id, status, killed_by=..., kill_reason=...)` | `status`, `ended_at`, kill fields |
| Teardown is checked | `record_cleanup(conn, run_id, status, error)` | `cleanup_status`, `cleanup_error` |

A test case's `result` is `pass`, `fail`, `error` or `not_run`; `EVALUATION_RESULTS` converts the
Evaluation Framework's `PASS`, `FAIL` and `INTERRUPTED`. Results can be recorded only while the run
is `running`, and recording a test case again replaces its result. `finish_run` marks any test case
still `pending` as `not_run`. `record_metrics` can be called at any time, including after the run
ends, and `RunResourceMonitor.summary()` (4.2) has the two values it takes; a stored peak only goes
up. `record_cleanup` takes `verified` or `failed`, with `error` saying what was left behind.

**When an operator kills a run**, the kill endpoint records it with `claim_kill` before tearing the
environment down, and with `finish_run(..., "killed")` afterwards. While the kill is in progress,
`mark_run_started` and `finish_run` with any other status raise `InvalidRunTransition`, and once
the run is killed, so do `record_test_result` and `finish_run`. The Testing Center should take
that error to mean the run was killed: stop executing test cases, and if it was still creating
the environment, destroy it.

## Writing a run's attacker events

`GET /api/runs/{run_id}/events` reads the run's event log from a file, not the database. The
Testing Center (4.4.3) writes it, and `backend/src/ocmer/services/event_log.py` defines where it
is and how it's read:

- **Where:** `data/runs/<run_id>/events.jsonl`, from `event_log_path(run_id)`. It raises
  `ValueError` for an ID that breaks the range ID rule, so a bad ID can't reach another run's
  file. `data/` is git-ignored, and `run-backend.ps1` mounts it into the backend container.
- **Format:** JSON Lines, one `AttackerEvent` per line, written with `event.model_dump_json()`,
  each line ending in a newline. Add each event to the end of the file as it happens, with times
  that include a time zone. The API sorts by `timestamp` and returns UTC, and events with the same
  time stay in the order they were written.
- **Reading while the run executes:** a line counts once its newline is written, so the dashboard
  can read the file while it's being written. A line that isn't a valid event, has a time with no
  time zone, or names a different `run_id` is skipped and logged, and the other events are still
  returned.

A run with no file yet returns `[]`, and an ID with no run record returns 404 even if a file
exists. The `ocmer.execution_telemetry_logs` table from migration 0001 isn't used for attacker
events.

## Questions settled by the scenario schema

This contract left two questions open. The scenario schema (2.1.1, `data/scenario.schema.json`)
answered both, without changing this contract.

- **Does a scenario name its target template?** Yes, exactly one `target_template`, as in the
  backlog, rather than the ERD's separate Scenario and Environment joined in a Test Plan. To test
  a capability on several environments, write one scenario per template, or vary
  `environment_config`. Every run of a scenario therefore uses the same template.
- **Where is the capability under test recorded?** In the scenario's `vulnerability` (`id`,
  `name`, `version`). A run links to its scenario through `scenario_id`, so runs don't repeat
  these fields. The schema describes `version` as the version of the vulnerability definition or
  capability under test; comparing runs across exploit versions would need the exploit and its
  version as their own scenario field.

## Changing the contract

1. Edit `backend/src/ocmer/api/schemas/runs.py` (and `run_examples.py` next to it if the example changes).
2. Regenerate the schema and commit it: `cd backend && uv run python -m ocmer.api.openapi_export`

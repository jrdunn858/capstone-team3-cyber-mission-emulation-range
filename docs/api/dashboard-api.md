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
| GET | `/api/runs/{run_id}` | 200 `RunDetail` | 404 | 5.3.1 |
| GET | `/api/runs/{run_id}/events` | 200 array of `AttackerEvent`, oldest first | 404 | 5.3.2 |
| POST | `/api/runs/{run_id}/kill` | 202 `KillResponse` | 404, 409 if not pending or running, 422 | 5.4.1 |

Until each task lands, the endpoint returns **501 Not Implemented**; `GET /api/runs` (5.2.1) is
built. Errors use FastAPI's `{"detail": "..."}` shape. An endpoint that uses the database
answers **503** with `{"detail": "The database is not reachable."}` when PostgreSQL can't be
reached; the text never names the database host or user.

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
need to show which environment change broke a test.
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
`killed_by`, `killed_at` and `kill_reason` are null unless the run was killed.

**Kill is asynchronous.** `POST .../kill` returns 202 with `killed_by`, `killed_at` and
`kill_reason` as soon as the request is accepted. The run's status changes to `killed` once the Testing
Center has stopped it (target: within 10 seconds); the dashboard polls the run detail.
`requested_by` defaults to `operator` until the system has user accounts.

**Attacker events** come from the run's JSON Lines log (4.4). Each event has `timestamp`,
`run_id`, optional `test_case_id`, `action` and optional `detail`.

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

# Dashboard API contract (task 5.1.1)

Draft contract between the FastAPI backend and the Vue dashboard. The source of truth is
`backend/src/ocmer/api/models.py`; [`openapi.json`](openapi.json) is generated from it.
Run the API and open <http://127.0.0.1:8000/docs> to see every endpoint with example
requests and responses.

## Endpoints

| Method | Path | Success | Errors | Implemented in |
|---|---|---|---|---|
| GET | `/api/runs` | 200 `RunListResponse`, newest first | — | 5.2.1 |
| GET | `/api/runs/{run_id}` | 200 `RunDetail` | 404 | 5.3.1 |
| GET | `/api/runs/{run_id}/events` | 200 `RunEventsResponse`, oldest first | 404 | 5.3.2 |
| POST | `/api/runs/{run_id}/kill` | 202 `KillResponse` | 404, 409 if not pending or running, 422 | 5.4.1 |

Until each task lands, the endpoint returns **501 Not Implemented**. Errors use FastAPI's
`{"detail": "..."}` shape.

## Decisions for review

**Run status** (`RunStatus`): `pending`, `running`, `passed`, `failed`, `killed`, `error`.
`pending` and `running` are active and can be killed.
*Jacob (2.4.2): please use these values for the run table's status column, or propose changes here.*

**Test case result** (`TestCaseOutcome`): `pass`, `fail`, `not_run`, `error`. A test case that did
not complete is `not_run` or `error`, never `pass`.
*Sean (4.1.1): please confirm these match the evaluation result schema.*

**IDs**: `run_id`, `scenario_id` and `test_case_id` are strings. `test_case_id` is the stable ID
from the scenario file (2.1.2).

**Times** are UTC ISO 8601. Durations are seconds.

**Missing data is `null`, not `0`.** `peak_cpu_percent`, `peak_memory_mb` and `cleanup` are null
when they were not recorded, so the dashboard can show "Not recorded".

**Kill is asynchronous.** `POST .../kill` returns 202 with the termination record (who, when,
why) as soon as the request is accepted. The run's status changes to `killed` once the Testing
Center has stopped it (target: within 10 seconds); the dashboard polls the run detail.
`requested_by` defaults to `operator` until the system has user accounts.

**Attacker events** come from the run's JSON Lines log (4.4). Each event has `timestamp`,
`run_id`, optional `test_case_id`, `action` and optional `detail`.

## Changing the contract

1. Edit `backend/src/ocmer/api/models.py` (and `examples.py` if the example changes).
2. Regenerate the schema: `cd backend && uv run python -m ocmer.api.openapi_export`
3. Run `uv run pytest`. A test fails if `openapi.json` is out of date or an example no longer
   matches its model.

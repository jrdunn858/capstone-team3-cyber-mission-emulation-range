# Dashboard mock fixtures (task 5.1.2)

Sample API responses for running the dashboard in mock mode without the backend. They follow
the dashboard API contract in [`docs/api/dashboard-api.md`](../../../../docs/api/dashboard-api.md),
and the file layout mirrors the API paths so mock mode (5.1.4) can map a request straight to a file:

| File | API request |
|---|---|
| `runs.json` | `GET /api/runs` (newest first) |
| `runs/<run_id>.json` | `GET /api/runs/{run_id}` |
| `runs/<run_id>/events.json` | `GET /api/runs/{run_id}/events` (oldest first) |

A run ID with no file should return 404, which covers the "Run not found" page (5.3.4). Kill
responses are built by the mock client, not stored here, and `run-0006`'s kill fails (see
`KILL_UNAVAILABLE_RUNS` in `src/api/mock.ts`).

All text values are placeholders ("Placeholder action 1", `event_a`, `setting_1`). Replace them
with realistic scenario wording when it is available; keep the structure and edge cases.

## Runs and what each one covers

| Run | Status | Covers |
|---|---|---|
| `run-0006` | pending | Not started; all 5 test cases `pending`; no events (5.3.7 "No events recorded"); measurements not recorded (5.3.6 "Not recorded"); kill button shown (5.4.2), but the kill fails with 502 as if Docker weren't running, and the run stays pending (5.4.3). |
| `run-0005` | running | No end time; first test case passed, the rest `pending`; kill button shown (5.4.2). |
| `run-0004` | killed | `killed_by`, `killed_at` and `kill_reason` set, shown in the kill record; results up to the kill, the rest `not_run` (5.4.3). |
| `run-0003` | error | Environment could not be created; every test case `not_run`; no events. |
| `run-0002` | failed | 5 test cases, 2 fail (5.3.5); cleanup failed with leftover resources (5.3.6); peak memory not recorded. Differs from `run-0001` only in `setting_1`, for run comparison (5.8). |
| `run-0001` | passed | Every test case passed; all measurements recorded; cleanup verified. |

Together the six runs cover every run status the StatusBadge shows (5.2.4).

## Changing the fixtures

Keep them consistent with the contract: field names and enum values from
`backend/src/ocmer/api/schemas/runs.py`, each `runs.json` entry matching its detail file,
`duration_seconds` equal to `ended_at` minus `started_at`, and no `pending` test cases on a
finished run. A scenario names one target template (scenario schema, 2.1.1), so every run of
the same `scenario_id` uses the same `target_template`.

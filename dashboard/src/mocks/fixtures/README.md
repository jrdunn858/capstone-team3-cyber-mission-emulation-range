# Dashboard mock fixtures (task 5.1.2)

Sample API responses for running the dashboard in mock mode without the backend. They follow
the dashboard API contract in [`docs/api/dashboard-api.md`](../../../../docs/api/dashboard-api.md),
and the file layout mirrors the API paths so mock mode (5.1.4) can map a request straight to a file:

| File | API request |
|---|---|
| `runs.json` | `GET /api/runs` (newest first) |
| `runs/<run_id>.json` | `GET /api/runs/{run_id}` |
| `runs/<run_id>/events.json` | `GET /api/runs/{run_id}/events` (oldest first) |
| `ranges.json` | `GET /api/ranges` (flagged first, then by ID) |
| `ranges/<range_id>.json` | `GET /api/ranges/{range_id}` |
| `scenarios.json` | `GET /api/scenarios` (oldest first); `src/api/mock.ts` applies `?approval_status=` |
| `scenarios/<scenario_id>.json` | `GET /api/scenarios/{scenario_id}` |
| `scenarios/approval-counts.json` | `GET /api/scenarios/approval-counts` |
| `ollama/status.json` | `GET /api/ollama/status` |

A run ID with no file should return 404, which covers the "Run not found" page (5.3.4). Kill
responses are built by the mock client, not stored here, and `run-0006`'s kill fails (see
`KILL_UNAVAILABLE_RUNS` in `src/api/mock.ts`). A range ID with no file also returns 404, except
`run-0006`, whose details fail with 502 (see `UNREACHABLE_RANGES` in the same file). A successful
kill removes the run's range until the page is reloaded.

Run on an approved scenario (5.5.4) is answered by the mock client too. It adds a pending run in
memory, `run-0007` first, which shows in the runs list and can be opened and killed. Nothing carries
a mock run out, so it stays pending until the page is reloaded, which also removes it. `scn-c`'s run
can't be started (see `RUN_UNAVAILABLE_SCENARIOS` in `src/api/mock.ts`), so its page shows the error
message.

Approve and Reject on a draft's review page (5.5.3) are answered by the mock client as well. The
decision changes the scenario, its row on the Scenarios page and the System page's counts in memory,
until the page is reloaded, so `scn-d` can be approved and then run, or rejected. Deciding on `scn-f`
fails (see `DECISION_UNAVAILABLE_SCENARIOS` in `src/api/mock.ts`), so the review page shows the error
message.

The New scenario form (5.5.2) is drawn from `GET /api/scenarios/schema`, which mock mode answers with
the repo's own `data/scenario.schema.json`, not a fixture, so it's always the format the backend
checks against. Its Save is answered by the mock client: it checks the scenario in the backend's
order (the format's rules, a target template other than `linux-basic`, an ID that names a page, then
409 for an ID that's saved or a name another scenario has) and adds it, approved, in memory, so it
shows on the Scenarios page and the System page's counts, its page opens and Run works on it, until
the page is reloaded. `scn-c`'s `linux-hardened` is refused, so saving with it shows a problem only
the backend finds. Saving with the ID `scn-unavailable` fails with 503 (see `SAVE_UNAVAILABLE_IDS`
in `src/api/mock.ts`), so the form shows the error message.

All text values are placeholders ("Placeholder action 1", `event_a`, `setting_1`). Replace them
with realistic scenario wording when it is available; keep the structure and edge cases.

## Runs and what each one covers

| Run | Status | Covers |
|---|---|---|
| `run-0006` | pending | Not started; all 5 test cases `pending`; no events (5.3.7 "No events recorded"); measurements not taken yet (5.3.6 "Not measured yet"); kill button shown (5.4.2), but the kill fails with 502 as if Docker weren't running, and the run stays pending (5.4.3). |
| `run-0005` | running | No end time; first test case passed, the rest `pending`; peak CPU and memory so far, as the pipeline saves them while a run goes (5.14.2); kill button shown (5.4.2). |
| `run-0004` | killed | `killed_by`, `killed_at` and `kill_reason` set, shown in the kill record; results up to the kill, the rest `not_run` (5.4.3). |
| `run-0003` | error | Environment could not be created, with the reason in `error_reason` (5.14.1); never started, so no start time or duration; every test case `not_run`; no events. |
| `run-0002` | failed | 5 test cases, 2 fail (5.3.5); cleanup failed with leftover resources (5.3.6); peak memory not recorded. Differs from `run-0001` only in `setting_1`, for run comparison (5.8). |
| `run-0001` | passed | Every test case passed; all measurements recorded; cleanup verified. |

Together the six runs cover every run status the StatusBadge shows (5.2.4).

## Ranges and what each one covers

| Range | Status | Covers |
|---|---|---|
| `run-0002` | stopped | Flagged: its run has failed. Its container and network are the ones in that run's cleanup error. |
| `run-0099` | partial | Flagged: named like a run's environment, but no run has this ID. One container running, one stopped. |
| `range-001` | stopped | Made by hand, so no run and no flag. |
| `range-002` | missing | Made by hand. In the registry, but its containers and network are gone: not flagged, with a warning badge and an explanation (5.11.2). |
| `run-0005` | running | Its run is running, so no flag. Has current CPU and memory. |
| `run-0006` | created | Its run is pending, so no flag. Its details fail with 502, so there is no details file (5.11.2). |

Together the six ranges cover every range status. The "no ranges" and "Docker can't be reached"
states of the whole page can't be shown from fixtures; check them with `npm run dev:api`.

`ollama/status.json` shows the AI planner as available. To see "Model missing", set its
`model_available` to false. "Not available" comes from an error, so check it with `npm run dev:api`
while Ollama isn't running.

## Scenarios and what each one covers

| Scenario | Approval | Covers |
|---|---|---|
| `scn-a` | approved | A scenario a person saved, so nobody decided it; 3 runs; a description and 5 test cases, as in its runs. Run starts a new run and opens it (5.5.4). |
| `scn-b` | approved | An AI draft someone approved, with who, when and a note; 2 runs; no vulnerability ID. Run works here too. |
| `scn-c` | approved | The `linux-hardened` template; 1 run. Run fails with 503 as if the database were down, and no run is created (5.5.4). |
| `scn-d` | pending_approval | An AI draft waiting for approval, so it offers Review; no runs. Approve and Reject work on its review page (5.5.3). |
| `scn-e` | rejected | Rejected, with who, when and why; no environment settings; no runs. |
| `scn-f` | pending_approval | A second AI draft waiting for approval; no runs. Approve and Reject fail with 503 as if the database were down, and nothing changes (5.5.3). |

`scenarios/approval-counts.json` counts these six. Every status has a scenario, so the Scenarios
page's empty states can't be shown from fixtures; check them with `npm run dev:api`.

## Changing the fixtures

Keep them consistent with the contract: field names and enum values from
`backend/src/ocmer/api/schemas/runs.py`, `ranges.py` and `saved_scenarios.py`, each `runs.json`,
`ranges.json` and `scenarios.json` entry matching its detail file, a range's `run_status` matching
its run's `status`, `duration_seconds` equal to `ended_at` minus `started_at`, and no `pending` test
cases on a finished run. A scenario names one target template (scenario schema, 2.1.1), so every run
of the same `scenario_id` uses the same `target_template`, and a scenario's `run_count` is how many
runs in `runs.json` have its `scenario_id`.

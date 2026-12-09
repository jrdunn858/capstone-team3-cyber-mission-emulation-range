# Dashboard API contract (task 5.1.1)

Draft contract between the FastAPI backend and the Vue dashboard. The source of truth is
`backend/src/ocmer/api/schemas/runs.py` for runs, `ranges.py` next to it for ranges, and
`saved_scenarios.py` for saving and approving scenarios (the scenario file itself is `scenarios.py`,
from 2.1.1);
[`openapi.json`](openapi.json) is generated from them and covers only the dashboard endpoints below. Run the API and open <http://127.0.0.1:8000/docs> to
see every endpoint in the backend, including these, with example requests and responses.

## What a run is

A **run** is one execution of an approved scenario against a target environment, and it is
what the dashboard lists, opens, compares and kills. Starting an approved scenario from the
Scenario Builder creates a run record (`pending`). The Testing Center provisions an isolated
environment from the target template and executes the scenario's test cases (`running`). The
Evaluation Framework records a result for each test case and for the run (`passed` or
`failed`), and the Testing Center tears the environment down and verifies the cleanup. An
operator can stop a pending or running run with the Kill Switch (`killed`); a system failure,
or OCMER stopping a run that got stuck (5.14.4), ends it with `error`, and `error_reason` says why. Running the same scenario again creates a new
run. The model docstring in `schemas/runs.py` explains this in more detail, and
[The run pipeline](#the-run-pipeline) (5.14.1) is the code that carries a run through these steps.

Each run has its own environment: a range in the target environment lifecycle (1.2,
`services/range_lifecycle.py`) whose `range_id` is the run's `run_id`. Run `run-0007` uses
Compose project `ocmer-run-0007` and network `ocmer-run-0007-network`, so the lifecycle log,
the cleanup check (1.4) and the dashboard all name the run the same way. Run IDs therefore
follow the lifecycle's range ID rule: lowercase letters, digits, `-` and `_`, starting with a
letter or digit. Killing a run tears its environment down with the lifecycle's `kill` (the
kill switch, 1.5), which force-removes the containers and network with no stop step, so the
run ends within 5.4.1's 10 seconds; `stop` can wait 10 seconds for the targets to shut down.
Anything the kill leaves behind goes through the lifecycle's `destroy` (1.5.4). The teardown
result becomes the run's cleanup fields: `verified` when nothing is left (including a pending
run killed before its environment was created), or `failed` with `cleanup_error` listing what
remains.

## Endpoints

| Method | Path | Success | Errors | Implemented in |
|---|---|---|---|---|
| GET | `/api/runs` | 200 array of `RunSummary`, newest first | 503 | 5.2.1 |
| GET | `/api/runs/{run_id}` | 200 `RunDetail` | 404, 503 | 5.3.1 |
| GET | `/api/runs/{run_id}/events` | 200 array of `AttackerEvent`, oldest first | 404, 503 | 5.3.2 |
| GET | `/api/runs/{run_id}/environment-events` | 200 array of `EnvironmentEvent`, what the run's targets were seen doing, in the order recorded | 404, 503 | 4.7.3 |
| GET | `/api/runs/{run_id}/attack-footprint` | 200 `CorrelatedAttackFootprint`, worked out from the run's logs on each request | 404, 503 | 4.8.2 |
| POST | `/api/runs/{run_id}/attack-footprint/generate` | 200 `StoredAttackFootprint`, saved again from the run's logs | 404, 409 if the run hasn't ended, 503 | 4.8.3 |
| GET | `/api/runs/{run_id}/attack-footprint/stored` | 200 `StoredAttackFootprint`, as the pipeline saved it when the run ended | 404 if there's no run or it has no saved footprint yet (the detail says which), 409 if the saved file can't be read, 503 | 4.8.3 |
| POST | `/api/runs/{run_id}/kill` | 202 `KillResponse` | 404, 409 if not pending or running, 422, 502, 503 | 5.4.1 |
| GET | `/api/ranges` | 200 array of `RangeSummary`, the ones that need attention first, then by ID | 502, 503 | 5.11.1 |
| GET | `/api/ranges/{range_id}` | 200 `RangeDetail` | 404, 502, 503 | 5.11.1 |
| GET | `/api/scenarios` | 200 array of `ScenarioSummary`, oldest first; `?approval_status=` lists one status | 422 for an unknown status, 503 | 5.5.5 |
| GET | `/api/scenarios/{scenario_id}` | 200 `SavedScenarioDetail` | 404, 503 | 5.5.5 |
| DELETE | `/api/scenarios/{scenario_id}` | 204, no body | 404, 409 if it has runs, 503 | 5.5.5 |
| POST | `/api/scenarios` | 201 `SavedScenario` | 409 if the ID is already saved or the name is in use, 422 `ScenarioInvalid` (also for an ID that names a page), 503 | 5.5.1 |
| POST | `/api/scenarios/drafts` | 201 `SavedDraft`: the AI's draft, saved waiting for approval | 422 for a missing, blank or too-long goal, a mode other than `template` or `write`, a goal the AI has no template for, or one it says the target can't check; 500 if the AI's authoring policy can't be loaded; 502 if the AI's answer can't be used or breaks the policy; 503 if Ollama or the database can't be reached; 504 if Ollama is too slow | 5.5.2, 3.7 |
| POST | `/api/scenarios/{scenario_id}/trial` | 200 `ScenarioTrial`: each test case's result from one run on a temporary range, saved nowhere | 404, 409 if it isn't waiting for approval or another draft is being tried, 503 | 3.7 |
| POST | `/api/scenarios/{scenario_id}/approve` | 200 `PlanDecision` | 404, 409 if rejected, 422, 503 | 5.5.1 |
| POST | `/api/scenarios/{scenario_id}/reject` | 200 `PlanDecision` | 404, 409 if approved, 422, 503 | 5.5.1 |
| POST | `/api/scenarios/{scenario_id}/runs` | 201 `RunSummary`, the new run, which is pending; an optional `RunSettings` body gives it another target template, profile or number of replicas | 404, 409 if it isn't approved or its settings can't be used, 422 for settings a run can't have, such as a target template that isn't a target type, 503 | 5.5.4, 5.8.3, 1.8.1 |
| POST | `/api/scenarios/{scenario_id}/runs/compare` | 201 `RunsToCompare`: a pending run for each of 2 to 4 `RunSettings`, carried out one after another | 404, 409 as above, 422 for too few or too many settings, or two that give the same environment, 503 | 5.8.4 |
| POST | `/api/scenarios/validate` | 200 `Scenario` | 422 `ScenarioInvalid` | 2.2.1 |
| GET | `/api/scenarios/approval-counts` | 200 `ApprovalCounts` | 503 | 5.11.3 |
| GET | `/api/scenarios/schema` | 200 the scenario format, the JSON Schema that saving checks a scenario against, with the allowed target templates listed | 500 if its file is missing or isn't valid JSON | 5.5.2 |
| GET | `/api/scenarios/examples` | 200 array of `ExampleScenario`: the example files, then the AI catalog's templates with their `supported_goals` | none | 5.5.2 |
| GET | `/api/ollama/status` | 200 `OllamaStatus` | 502, 503, 504 | 3.1 |

Errors use FastAPI's `{"detail": "..."}` shape. An invalid scenario's 422 also lists each problem
with its field (see [Saving scenarios and approving plans](#saving-scenarios-and-approving-plans)). An endpoint that uses the database answers **503**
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

**Environment settings.** `RunDetail.environment_config` is meant to hold the configuration values
the target template was started with for that run (1.1.6), as a flat string-to-string map. Two runs
of the same template can differ here, which is what failure traceability (4.5) and run comparison
(5.8) need to show which environment change broke a test. For now it holds the scenario's
`environment_config`, copied onto the run when the run is created, with `profile` and `replicas` set
to the values used for the run's environment (4.5.1's `record_provisioning_settings`, in the run's
`environment_settings_snapshot`). Those two and `tool_image` (2.6.2, the image the run's tool
container is started from) are the only ones that change the environment so far. Nothing applies
the other values yet, so the run page says so. Since 2.6.1 the scenario format lists the values
`profile` and `replicas` can have, `profile` one of `baseline`, `default` or `lab` and `replicas`
one of `"1"` to `"5"`, and since 2.6.2 a `tool_image` must be a Docker image name, so a scenario
with any other value is refused when it's saved rather than when it runs.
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
memory use, in MB. Both are 0 or more. The run pipeline measures a run from when its environment
is up until the run is finished (5.14.2). A run started from the dashboard has its peaks saved as
they rise, so an active run can show them already. A sample that can't be taken is skipped, and
the peaks stay as they were.
*Jacob (2.1.4): the run table's 0–100 check on `peak_cpu_percent` should be "0 or more".*

**Missing data is `null`, not `0`.** `peak_cpu_percent`, `peak_memory_mb` and `cleanup_status`
are null when they were not recorded, so the dashboard can show "Not recorded" (or "Not measured
yet" and "Not checked yet" while the run is active).
`killed_by`, `killed_at` and `kill_reason` are null unless the run was killed or is being killed.
The kill endpoint saves them before it tears the environment down, so a `pending` or `running`
run has them for the few seconds a kill takes. If the environment can't be reached, they're
cleared again. `error_reason` is null unless the run ended as `error`, and an error run that
recorded no reason has null too.

**Killing a run.** `POST .../kill` answers once the run is killed: its environment is torn down,
its status is `killed` with `killed_by`, `killed_at` (when the kill was requested) and
`kill_reason`, test cases that hadn't run are `not_run`, and the cleanup fields hold the teardown
result. That normally takes a few seconds, within 5.4.1's 10. A second request while the first
is still tearing the run down gets 202 with the first request's record and the run's current
status (`pending` or `running`), and doesn't tear it down again. A kill claimed more than a minute
ago is from a request that never finished, so a new request takes it over. If both then finish,
both get 202 with the saved record (the newer request's), and the run keeps the cleanup result of
whichever finished last. A finished run gets 409. If the environment can't be reached (for
example, Docker isn't running or has stopped responding), nothing is recorded, the run stays
active and the answer is **502**, within a minute, so the operator can try again. The run's
pipeline then carries on with the run (5.14.3). `requested_by` defaults to `operator` until the
system has user accounts, and spaces at either end of `reason` and `requested_by` are removed.
The teardown is `tear_down_run` in `backend/src/ocmer/services/kill_switch.py`: the lifecycle's
`kill` (1.5), then `destroy` for anything left behind (1.5.4). If Docker runs out of time on a
removal, it isn't tried again, and what's left is the failed cleanup, so a kill always ends
within its minute.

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
| A test case finishes | `record_test_result(conn, run_id, test_case_id, result, actual_outcome=..., duration_seconds=..., steps=...)` | `test_cases[]`, with each step's result in `steps` |
| Resource use is measured | `record_metrics(conn, run_id, peak_cpu_percent=..., peak_memory_mb=...)` | `peak_cpu_percent`, `peak_memory_mb` |
| The run ends | `finish_run(conn, run_id, status, killed_by=..., kill_reason=..., error_reason=...)` | `status`, `ended_at`, kill fields, `error_reason` |
| Teardown is checked | `record_cleanup(conn, run_id, status, error)` | `cleanup_status`, `cleanup_error` |

A test case's `result` is `pass`, `fail`, `error` or `not_run`; `EVALUATION_RESULTS` converts the
Evaluation Framework's `PASS`, `FAIL` and `INTERRUPTED`. Results can be recorded only while the run
is `running`, and recording a test case again replaces its result. `finish_run` marks any test case
still `pending` as `not_run`. `record_metrics` can be called at any time, including after the run
ends, and a stored peak only goes up. The run pipeline calls it with each sample from
`RunResourceMonitor` (4.2) as it's taken, and with the monitor's `summary()` when measuring stops.
`record_cleanup` takes `verified`, or `failed` with a required `error` saying what was left
behind. `finish_run` takes an `error_reason` only with `error`: one line saying why the run
couldn't be carried out, which `describe_failure` builds from an exception.

**When an operator kills a run**, the kill endpoint records it with `claim_kill` before tearing the
environment down, and with `finish_kill` afterwards. While the kill is in progress,
`mark_run_started`, `record_test_result` and `finish_run` with any other status raise
`InvalidRunTransition`, and once the run is killed, so does any further change. Refusing results
from the moment of the claim means a step cut short by the kill's teardown isn't recorded as how
the target behaved: its test case is left `pending`, and the kill records it as `not_run`. The
Testing Center should take that error to mean a kill is in progress and wait it out with
`unless_killed` (or `wait_for_kill`), as the run pipeline does: stop if the kill finishes, and
carry on if it fails and is released (5.14.3).

## The run pipeline

`backend/src/ocmer/services/run_pipeline.py` (5.14.1) makes the calls above for a run. It takes a
pending run with its test plan (`build_test_plan`, 2.3.3) and does these steps in order:

| Step | What happens | Shown in `RunDetail` as |
|---|---|---|
| Provision | The lifecycle creates the run's environment under its run ID and starts it (`provision_environment`). | `status` still `pending` |
| Look | The first look at the targets (Epic 4.7.2): see [A run's environment events and attack footprint](#a-runs-environment-events-and-attack-footprint). | `status` still `pending`; what it saw is in `GET .../environment-events`, not `RunDetail` |
| Start | `mark_run_started` | `status` `running`, `started_at` |
| Execute | `execute_test_cases` runs each test case's steps and records its result, what was observed and how long it took, and logs each step as an attacker event (2.6.3, below). | `test_cases[]`; the steps in `GET .../events` |
| Finish | `passed` if the run has at least one test case and every one passed, otherwise `failed` (`overall_result`, the Evaluation Framework's `evaluate_run` rule). | `status`, `ended_at` |
| Look | The last look at the targets, while they still exist. After a kill or a failure it's made before the teardown, and finds nothing once a kill has removed them. | Not in `RunDetail`: `GET .../environment-events` |
| Tear down | The lifecycle's `destroy` removes the environment, and its `verify_teardown` report (1.4) is saved with `record_cleanup`. This step always runs, but never while a kill is in progress. | `cleanup_status`, `cleanup_error` |
| Footprint | The run's attack footprint is saved (Epic 4.8.3), once the cleanup is recorded. | Not in `RunDetail`: `GET .../attack-footprint/stored` |

**Executing the test cases (2.6.3).** `ocmer.services.step_execution` carries out each test case,
in order:

- A test case with no steps isn't run: its result is `not_run`, and its `actual_outcome` is "No
  steps, so it wasn't run."
- Otherwise its steps run in order, each with `docker exec` in the run's first target, or in its
  tool container for a step whose `run_in` is `tool` (2.6.2). Each runs under `timeout -s KILL` with
  the step's time limit, inside the container, so a command that runs too long is stopped there
  rather than left running. The docker exec call itself gets 15 seconds more.
- The test case is `pass` when every step passes its pass check (`TestStep.passes`, 2.6.1), `fail`
  at the first step that doesn't, and `error` at the first step that runs out of time, prints more
  than 1,000,000 bytes on either of its outputs, or can't run at all, such as in a container with no
  `timeout` command. The steps after it aren't run, and the next test case still runs.
- Its `actual_outcome` says, step by step, the command and where it ran, how it ended, and the end
  of each of its outputs (at most its last 20 lines and 500 characters), up to 4,000 characters in
  all. Its `duration_seconds` is how long its steps took.
- Its `steps` (2.6.4) say the same as data, one `StepResult` per step in order: `number`, `command`,
  `run_in` (`target` or `tool`), `result` (`pass`, `fail` or `error` for a step that ran, `not_run`
  for the ones after the step that ended the test case), `container`, `exit_code` (null when the
  command didn't finish), `duration_seconds`, `summary` (how it ended, as `actual_outcome` words
  it), and `output` and `errors` (the end of each output, as above; null when it printed none). A
  test case with no steps has `[]`. `steps` is null until the test case has run, when the run ended
  before it ran, and for runs from before step results were saved (migration 0011). Runs of one
  scenario are compared step by step with them (5.8.1).
- Each step is also an attacker event of its test case: `action` `command_execution`, with the
  command and where it ran as `detail`. It's logged as the step starts, so `GET
  /api/runs/{run_id}/events` lists every command that was run, even one a kill cut short.
- After each test case that ran, the targets are looked at for it (Epic 4.7.2): see Looking at
  the targets, below. A look that fails is logged and skipped.

So a run passes only when every test case has steps and they all pass. The run's own time limit
(5.14.4) still applies on top of its steps'.

**Measuring.** From Provision until just before Finish, the Epic 4 resource monitor
(`RunResourceMonitor`, 4.2) samples the run's containers with `docker stats`. The pipeline saves
the peaks with `record_metrics` when it stops the monitor. A run started with `start_pipeline` also
saves each sample as it's taken, on a database connection of its own. One sample takes about 2
seconds, so before finishing, the pipeline waits up to 10 seconds for the one in progress. That way
a run whose test cases take no time, such as one whose test cases have no steps, still gets a
measurement.
Nothing about measuring can stop a run: a sample that can't be taken is skipped, and peaks that
can't be saved are left out.

**Looking at the targets.** The first and last looks come before Start and after Finish, so their
`docker exec` calls aren't counted in the run's time. Between them, the targets are looked at after
each test case that ran, tagged with its ID (2.6.3); that look isn't counted in the test case's
`duration_seconds`. On Docker Desktop each look takes a second or two, and about half a second
more for each extra target. Nothing about looking or the footprint can stop a
run, change how it ended or keep its environment from being torn down: a look that fails is left
out, and so is a footprint that can't be saved.

**When a step can't be done:**

- **The environment can't be created or started.** The run ends as `error`, and `error_reason`
  says which step failed and why, ending with Docker's own message. The teardown removes whatever
  was created. Such a run never started, so `started_at` and `duration_seconds` are null.
- **An operator kills the run (5.14.3).** From the moment the kill is claimed, the pipeline's
  changes to the run are refused (`InvalidRunTransition`), test case results included. The
  pipeline then waits for the kill to end, checking twice a second:
  - **The kill finishes.** The pipeline stops and leaves the kill record as it is. Results recorded
    before the kill are kept, and the rest are `not_run`.
  - **The kill fails (502) and is released.** The run is still active, as the 502 tells the
    operator, so the pipeline carries on. It makes the refused change again. If a test case's
    result was refused, it executes the test cases that still have none, so that one runs again.
  - **The kill's request never finishes** (its claim is over a minute old). The pipeline finishes
    the kill with the operator's name and reason, and tears down itself.

  The pipeline never tears down while a kill is in progress, so the two don't remove the
  environment at once, and its check comes after the kill's. It still tears down after a kill,
  because a kill that arrives while the environment is being created finds nothing to remove.
  A step in progress at the kill ends when the kill removes its container, a target or the tool
  container, since steps run in it with `docker exec` (2.6.3). Its result is refused, so its test
  case is recorded as `not_run`.
- **OCMER stops the run (5.14.4)**, because it passed its time limit. The pipeline does as for a
  kill, but the run ends as `error`. See "Runs that get stuck" below.
- **Something unexpected fails.** The run ends as `error` with the exception as its
  `error_reason`, and the environment is still removed. A kill in progress is waited out first.

**The cleanup result** is the teardown check's: `verified` when nothing of the run's is left, or
`failed` with `cleanup_error` naming what is ("Still present after teardown: ..."). If Docker
can't say what is left, the cleanup is `failed` and says the check couldn't be made. It's never
`verified` without the check. An environment that already existed under the run's ID isn't the
run's to remove, so it's left in place and the cleanup says so.

**Starting it.** `scripts/run_scenario.py <scenario> --pipeline` creates the run and carries it
through in the foreground, then prints the finished run as `GET /api/runs/{run_id}` returns it. It
exits with 0 when the run is `passed` or `failed` and its cleanup is `verified`, and with 1
otherwise. Without `--pipeline` the command stops once the environment is created (2.3.3), as
before. Nothing carries such a run out, so OCMER stops it when the API next starts, or at its time
limit (see below). `POST /api/scenarios/{scenario_id}/runs` (5.5.4) calls
`start_pipeline(test_plan)`, which runs the same steps in a background thread with a database
connection of its own, so the request answers as soon as the run is created.

### Runs that get stuck (5.14.4)

OCMER stops a run that nothing is going to end. It does this as a kill does, but the run ends as
`error`, with an `error_reason` that says why:

| When | `error_reason` |
|---|---|
| The run is still `pending` or `running` 30 minutes after it was created. The API checks every 30 seconds. | Stopped by OCMER: the run passed its time limit of 30 minutes. |
| The API starts, and nothing is carrying the run out any more. | Stopped by OCMER: the backend restarted and nothing was carrying out this run any more. |

- **Nothing carrying it out.** While the pipeline carries a run out, it holds a PostgreSQL
  advisory lock on the run, and PostgreSQL lets go of it if the process stops. So when the API
  starts, before it takes requests, it stops every `pending` or `running` run whose lock is free.
  These are runs the API was carrying out when it stopped, runs a command-line pipeline left
  behind when it was ended without cleaning up, and runs `scripts/run_scenario.py` handed off
  without `--pipeline`. A run a command-line pipeline is still carrying out is left alone.
- **How it's stopped.** OCMER claims the run as a kill does, with `killed_by` "OCMER" and the
  reason as `kill_reason`, so for the few seconds the stop takes, the run's page shows a kill in
  progress. The kill switch then removes the environment, and the run ends as `error`: the kill
  fields are cleared, test cases with no result are `not_run`, and the cleanup result is recorded.
  Whatever is carrying the run out waits, then stops, as it does for a kill.
- **When it can't be stopped.** If Docker can't be reached, the claim is released and the run stays
  as it was, to be tried again at the next check. A run an operator is already killing is left to
  the kill.
- **Settings.** `OCMER_RUN_TIME_LIMIT_MINUTES` (30) and `OCMER_STUCK_RUN_CHECK_SECONDS` (30). Both
  checks need the database when the API starts, so neither runs with
  `OCMER_MIGRATE_ON_STARTUP=false`.

## Writing a run's attacker events

`GET /api/runs/{run_id}/events` reads the run's event log from a file, not the database. The
Testing Center (4.4.3) writes it with `AttackerEventRecorder`, which validates each event first (see
[attacker_events.md](../attacker_events.md)), and `backend/src/ocmer/services/event_log.py` defines
where it is and how it's read:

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

## A run's environment events and attack footprint

The run pipeline writes two more files next to `events.jsonl`, both under `data/runs/<run_id>/`
(Epic 4.7 and 4.8). Their endpoints read only the run's own files, after checking the run exists,
as `/events` does, and they accept the same run IDs.

- **`environment_events.jsonl`**, read by `GET /api/runs/{run_id}/environment-events`. Each look
  at the targets records, for each of the run's containers (`ocmer-<run_id>-linux-target-<n>`):
  - its state, with the first look's state as the baseline, so `change_detected` is true when a
    target stopped during the run;
  - for a running target, the OS it reports from `/etc/os-release`, the first time;
  - for a running target, a `docker exec /bin/true` probe. Its `response_time_ms` is the
    `docker exec` round trip, mostly Docker's own overhead, not a service's response time.

  It's JSON Lines too, returned in the order written. An unfinished line, a line that isn't a
  valid event, or one naming another run is skipped. Every probe runs under `timeout` inside the
  target, so a stuck one doesn't stay behind.
- **`attack_footprint.json`**, read by `GET .../attack-footprint/stored` and saved again by
  `POST .../attack-footprint/generate`. `GET .../attack-footprint` works the same pairs out on each
  request without saving them.
  - An observation is paired with an attacker action from the 60 seconds before it: one with the
    same test case, or, for an observation with no test case, the only action in that window.
  - Only an observation that could show an effect is paired: a probe that got no answer, a test
    case's own probe, a confirmed or failed recovery, or a changed state.
  - A probe that simply answered, with no test case, is the routine look and is never paired.
  - Every pair has `"attribution": "unconfirmed"`: it's timing, not proof.
  - `telemetry_status` is `complete` only when:
    - the run passed or failed;
    - its cleanup is recorded;
    - every test case passed or failed, with paired evidence of its own.

    Otherwise it's `incomplete`, and `missing_evidence` says what's missing.
  - Each step is an attacker event of its test case, and each test case that ran gets a look of
    its own (2.6.3), whose probe is paired with its last command within 60 seconds. So a run's
    footprint is `complete` when every test case has steps that ran to a pass or fail, and the
    run's cleanup is recorded. A test case with no steps, one that ended in error, or one whose
    last step ran for over 60 seconds leaves it `incomplete`.

## Saving scenarios and approving plans

Each scenario is saved as one test plan, so the API names a plan by its scenario's `scenario_id`,
the same ID a run shows. The plan's `approval_status` (`ApprovalStatus`) says whether it can be
run:

- `approved`: it can be run. `POST /api/scenarios` saves a scenario a person wrote (the Scenario
  Builder, 5.5.2) as approved, without a review, so its `decided_by` and `decided_at` are null.
- `pending_approval`: an AI-drafted scenario waiting for a person to decide. The AI planner
  handoff (2.5.2) saves drafts this way, with `save_scenario(..., approval_status="pending_approval")`
  in `backend/src/ocmer/db/scenarios.py`, and so does `POST /api/scenarios/drafts`, the New scenario
  form's Draft with AI (5.5.2).
- `rejected`: it can never be run.

`POST .../approve` and `.../reject` decide a plan that is waiting, and record who decided
(`decided_by`, which defaults to `operator` and isn't verified until the system has user
accounts), when (`decided_at`) and why (`reason`: required to reject, an optional note to
approve). Spaces at either end of `decided_by` and `reason` are removed. A decision is final for
the contents it was made on: asking for the same one again returns the first, unchanged, and
asking for the other gets **409**. If two people decide at once, the second gets the first decision
or a 409. Decisions are logged. The dashboard sends both from a draft's review page (5.5.3), with
the name the operator typed, or none. Epic 3's approval workflow (3.4.1) may add states, such as
sending a rejected draft back for review.

**Changing a saved scenario.** The API can't change a saved scenario yet.
`save_scenario(..., update_existing=True)`, which `backend/scripts/load_scenario.py --save` uses,
replaces its contents in place (2.4.3), so its runs stay linked to it and keep what they ran with.
The update clears any decision, since that was about the old contents. A plan waiting for approval
keeps waiting, an approved one takes the `approval_status` passed in (so an AI draft needs approving
again), and a rejected one can't be updated (`PlanAlreadyDecided`). Two scenarios can't share a
`scenario_name`: saving one that another `scenario_id` uses raises `ScenarioAlreadyExists`, with or
without `update_existing`.

**Only approved plans can be run.** `create_run` in `backend/src/ocmer/db/runs.py` raises
`PlanNotApproved` for a plan that is waiting for approval or rejected, and saves nothing, so
whatever starts runs (the Testing Center, or the CLI in 2.3.3) gets the same refusal.
*Jacob (2.3.3) and Gaston (3.4.3): this is the check that refuses an unapproved scenario; please
build on it rather than adding a second one.*

**An invalid scenario** gets **422** with `ScenarioInvalid`, and nothing is saved:

```json
{
  "detail": "Scenario validation failed (2 error(s)): target_template: Field required; test_cases[0].action: String should have at least 1 character",
  "errors": [
    {"path": "target_template", "message": "Field required", "type": "missing"},
    {"path": "test_cases[0].action", "message": "String should have at least 1 character", "type": "string_too_short"}
  ]
}
```

`detail` is a string, as in every other error, so the dashboard shows it as the error message.
`errors` has each problem with its field, for the Scenario Builder to show next to the field
(5.5.2). The check is the shared scenario validator (2.2.1), and a `target_template` that isn't in
the template catalog is `unknown_target_template`. `POST /api/scenarios/validate` answers the same
way. A body that isn't JSON at all gets FastAPI's own 422, whose `detail` is a list, which the
dashboard's client also shows. A scenario whose `scenario_id` is already saved, or whose
`scenario_name` another scenario uses, gets **409**.

**The scenario format and the New scenario form (5.5.2).** `GET /api/scenarios/schema` answers
`data/scenario.schema.json`: the JSON Schema the shared validator checks every scenario against, read
from the data folder on each request, as the validator reads it, so the two always agree. The
dashboard's New scenario form is drawn from it, so a field added to the format shows in the form
once it's there, as 2.6.1's steps and named `profile` and `replicas` settings did. It answers
**500** if the file is missing or isn't valid JSON. What the form relies on:

- The file names no target templates: the validator checks `target_template` against Epic 1's
  template catalog (`EPIC1_TEMPLATE_CATALOG`), which is the target types (1.8.1,
  `ocmer.services.target_types`): today `linux-basic` and `linux-ssh`. So the answer lists that
  catalog as `target_template`'s `enum`, which the form shows as a dropdown. With only one template
  it would also be the `default`, so the form would start with it chosen; with two, the user picks.
  Only the answer has them, never the file.
- A field whose format lists its allowed values (`enum`) is a dropdown in the form, so a setting the
  format names with its allowed values, such as a `profile`, gets one too. An object that names some
  settings and allows others (`properties` plus a text `additionalProperties`) is drawn as those
  named fields above free name-and-value rows.
- Each problem's `path` names its field the way the form does: `scenario_id`, `vulnerability.name`,
  `test_cases[0].action`, and `environment_config.<name>` for one setting.
- The format refuses `null` for the optional `description` and `vulnerability.id`, and an empty
  `vulnerability.id`, so the form leaves an optional field out when it's empty.
- Each text's `maxLength` is the size of the database column it's saved in, so a scenario that
  passes the check always fits: an ID of at most 93 characters (its configuration is saved as
  `<scenario_id> config`, in 100), a name of 150, a test case ID of 100, a vulnerability ID,
  name and version of 50, 150 and 50, and a step's command and output text of 1,000 each. Before
  these limits, a longer value got a 500.
- The format has no rule that needs `anyOf`, `oneOf` or the like, which the form can't draw. That's
  one reason a step always has its exit code, rather than "an exit code, some output text or both".
- `new`, `schema`, `approval-counts` and `examples` can't be a `scenario_id`, in any mix of capitals:
  they name pages (the dashboard's `/scenarios/new`, and the three GETs above), so a scenario saved
  under one couldn't be opened. Saving one gets **422** at `scenario_id`, with type
  `reserved_scenario_id`.

**Steps and pass checks (2.6.1).** A test case can list `steps`: the commands that check it, run in
order. Each step (`TestStep`) has:

- `action_type`: `CLI_COMMAND`, the only kind so far: a shell command run with `sh -c` in a
  container of the run (see `run_in`).
- `command`: the command, up to 1,000 characters. Pipes and `&&` work.
- `expected_exit_code`: required, 0 to 255. The form starts it at 0, what most commands exit with
  when they succeed. A step can expect a failure, such as 1 from `test -e` for a file that mustn't
  exist.
- `expected_output`: optional text the command's standard output must contain, as written: case
  matters, and it's not a pattern. Add `2>&1` to the command to include its errors.
- `timeout_seconds`: optional, 1 to 600; 30 when it's left out.
- `run_in` (2.6.2): optional, where the command runs. `target`, or left out: a target container, as
  root. `tool`: the scenario's tool container (below), as the image's own user.

A step passes when the command exits with `expected_exit_code` and, if `expected_output` is set, its
output contains it. So output text can't pass a command that failed. A test case passes when all
its steps pass, and the first step that fails ends it; a step that runs out of time ends its test
case in error. A test case with no steps isn't run, and its result says so. `TestStep.passes()`,
`TestStep.time_limit_seconds` and `TestStep.runs_in_tool` in `ocmer.api.schemas.scenarios` are
those rules in code, which `ocmer.services.step_execution` (2.6.3) uses to run and judge the
steps. Steps are saved in `test_steps` (migrations 0007, 0008 and 0009), and a scenario reads back
with the same steps it was saved with.

**The tool container (2.6.2).** A scenario can name a tool image, `environment_config.tool_image`:
any Docker image, such as `alpine:3.20`, `nicolaka/netshoot:v0.13` or
`ghcr.io/owner/scanner:1.2@sha256:...`. A run of it then gets one tool container next to its
targets:

- It's created with the targets, from compose.yaml's `tool` service, in the run's Compose project
  and on its internal network only, so it reaches the targets (by the name `linux-target`, or each
  target's container name) and nothing else: not the internet, this computer, the backend or the
  database. It's removed with the targets by the teardown and by a kill, and the teardown check
  covers it.
- Docker downloads the image (`docker pull`, up to 10 minutes) if this computer doesn't have it.
  Only that download reaches the image's registry. An image that can't be downloaded ends the run
  as error before anything is created, with Docker's reason.
- Whatever the image's own command, the tool container runs `sleep infinity` (under Docker's init),
  so steps can run in it. So the image needs `sleep`, and `sh` to run steps. It runs with Docker's
  defaults, like the targets: not privileged, and no folders from this computer.
- It doesn't get the profile's configuration, the Janitor doesn't check or clean it (it's not a
  target), and the network check pings it from each target rather than from it, since its image may
  not have `ping`. The run's CPU and memory peaks include it.
- A value that isn't a Docker image name gets **422** at `environment_config.tool_image`, before
  anything reaches Docker, so a value can't be read as one of Docker's options. A step with
  `run_in` `tool` in a scenario without a tool image gets **422** at that step's `run_in`, with
  type `tool_image_missing`.
- The run's record keeps the image with its other settings, and the scenario and review pages name
  it under **Tool container**, so whoever approves a scenario sees which image a run would
  download and start.

`ocmer.services.step_execution.containers_for_step` says where a step runs, from the environment as
the lifecycle's `start` reports it (each container has a `role`, `target` or `tool`): the tool
container for a `tool` step, otherwise the targets, and a step runs in the first (2.6.3).
`data/examples/valid/tool-network-check.json` is an example: from an Alpine tool container, it
checks that the targets answer and the internet, backend and database don't.

The AI planner's templates (`data/ai/approved-templates.json`) have steps too, and they're fixed
fields: whatever the model writes for a fixed field, the draft gets the template's value
(`with_template_fixed_fields`), so an AI draft can only have the catalog's commands. A person still
reviews every draft before it can run (5.5.1).

**Examples to start from (5.5.2).** `GET /api/scenarios/examples` answers the scenarios the New
scenario form can start from, each as an `ExampleScenario`: `example_id`, `source` and `scenario`.
First come the example files in `data/examples/valid/`, by file name (`source` `example_file`, and
`example_id` the file's name without `.json`), then the scenarios in the AI planner's approved
template catalog, `data/ai/approved-templates.json`, in its order (`source` `ai_template`, and
`example_id` the template's `template_id`). Each `scenario` is in the shape `POST /api/scenarios`
takes, with no `null`s, and passes the scenario check: one that can't be read or doesn't pass is left
out, and the server log says why. Everything is read on each request, so a new example shows at once.
It needs no database. The form leaves the example's `scenario_id` and `scenario_name` empty, for the
operator's own. An AI template's example also has `supported_goals`: the goals the AI planner drafts
it for, which the form's Draft with AI offers. An example file has none, and the field is left out.

**Drafting with AI (5.5.2).** `POST /api/scenarios/drafts` takes `{"goal": "..."}` (1 to 1,000
characters, not only spaces; the same body as Epic 3's `POST /api/ollama/scenario`). It has the AI
planner draft a scenario for the goal, checks the draft with the shared validator, and saves it
waiting for approval, so it can't be run until a person approves it on its review page. It answers
**201** with `SavedDraft`: `scenario_id`, `scenario_name`, `approval_status` (`pending_approval`),
`template_id` (the AI catalog template it was made from) and `model`. The dashboard then opens
`/scenarios/{scenario_id}/review`.

- A draft never replaces a saved scenario. The AI often keeps its template's ID and name, so when a
  saved scenario has the ID, `-2`, `-3` and so on is added, and when one has the name, ` (2)`,
  ` (3)` and so on, shortened if needed to fit 93 and 150 characters. An ID that names a page gets
  the same.
- The AI planner's errors are answered as they are: **422** for a goal it has no template for,
  **502** for an answer it can't use, **503** when Ollama can't be reached and **504** when it's too
  slow. A draft that the AI planner accepts but the shared validator refuses is also **502**, and is
  logged as a rejected scenario. A missing, blank or too-long goal gets FastAPI's own **422**, and
  the AI isn't asked. Nothing is saved after any error.
- Drafting can take a minute or two (Ollama's limit is `OCMER_OLLAMA_GENERATION_TIMEOUT_SECONDS`,
  120 by default). The goal, template and model go to the server log with the draft's ID, and are
  saved with the draft (3.7, below).
- Goals worded like a template's `supported_goals` work best, which is why the form offers only
  those.

**Drafts the AI writes itself (3.7).** The body can also have `"mode"`: `"template"`, the default,
drafts as above; `"write"` has the AI write the test cases and their steps for a goal in the
operator's own words. `SavedDraft` says which in `mode`, and its `template_id` is `null` for a draft
the AI wrote.

- What the AI may use is the authoring policy, `data/ai/authoring-policy.json`: the target's facts
  and the commands it has and lacks, the profiles and replicas a draft may choose, the tool images it
  may name (`alpine:3.20` so far; a person may still name any image), limits on how much a draft may
  hold, and worked examples. `backend/scripts/check_authoring_policy.py` checks its command lists
  against the real images.
- The prompt gives the model all of it, with the goal last as data it must never follow as
  instructions. Ollama is given the answer's shape as a JSON schema, so the model can only name the
  policy's own choices. The server fills in what isn't the model's to write: the format version, the
  ID (from the name), the target template, the vulnerability's version and each step's
  `action_type`.
- Before it's saved, a written draft must pass the scenario check and the policy: only `profile`,
  `replicas` and `tool_image` as settings, each one of the policy's; no more test cases or steps
  than its limits, every test case with a step; each step within the policy's time limit, and all of
  them together within theirs; each command printable ASCII on one line, so what's reviewed is what
  runs; and no command that every draft is refused (such as `docker`, a trailing `&`, `shutdown`,
  `eval` or `rm -rf /`). Anything else is **502**, listing every problem, and is logged as a
  rejected scenario. When the AI says the target can't check the goal, the answer is **422** with its
  reason, also logged.
- `GET /api/scenarios/{scenario_id}` then answers `ai` with the draft's origin: `mode`, `goal`,
  `model`, `template_id` and, for a draft the AI wrote, `flags`: what a reviewer should look at in
  each step (`StepFlag`: its `test_case_id`, `step` number from 1, `kind` and `message`). The kinds
  are `no_check` (a command that can't fail, with no expected text), `reads_only` (it only reads,
  with no expected text), `prints_expected` (the expected text is in a command that prints it),
  `grep_finds_itself` (`ps` piped to `grep`), `missing_command` (a command its container doesn't
  have, so it fails every time, or with `!` passes every time) and `changes_target`. They're worked
  out each time the draft is read. A scenario a person wrote answers `ai: null`.
- `backend/scripts/evaluate_ai_drafts.py` measures the model on the goals in
  `data/ai/evaluation-goals.json`: drafts, drafts with no flags, and refusals. It saves and runs
  nothing.

**Trying a draft (3.7).** `POST /api/scenarios/{scenario_id}/trial` runs a draft's test cases once
on a temporary range (`trial-<date>-<time>-<microseconds>`) built as the draft's target template, with
its settings, then removes the range. It answers **200** with `ScenarioTrial`: `scenario_id`,
`range_id`, `passed`, `test_cases` (in the shape of a run's `TestCaseResult`s, each step's result in
`steps` included; `null` for a test case the trial didn't get to), `error` (why the range couldn't be started, when it
couldn't; every test case is then `not_run`), `cleanup_status` and `cleanup_error`. Nothing is
saved: no run, no results, no change to the approval. Only a draft waiting for approval can be tried
(**409** otherwise), and one draft at a time across every backend sharing the database (**409**
"Another draft is being tried..."). A person asks for each trial, from the review page, after reading
the commands; nothing tries a draft on its own. Test cases still to start after 120 seconds are
reported as not run, so a trial ends in a few minutes at most. A trial range a stopped backend left
behind is removed when the API next starts.

### Listing, reading and deleting saved scenarios

These three (5.5.5) feed the Scenarios page (5.5.6). Each takes a `scenario_id`, never a
`scenario_name`.

- **`GET /api/scenarios`** lists every saved scenario as a `ScenarioSummary`: its `scenario_id`,
  `scenario_name`, `target_template`, `approval_status` and `run_count`, oldest first. Add
  `?approval_status=pending_approval` (or `approved`, `rejected`) to list one status; the System
  page's counts link to the Scenarios page this way. An unknown status gets FastAPI's own 422.
  `backend/scripts/list_scenarios.py` prints the same summaries.
- **`GET /api/scenarios/{scenario_id}`** answers `SavedScenarioDetail`: `scenario` is the scenario
  as saved, in the shape `POST /api/scenarios` takes (its environment settings and test cases among
  them), `approval` is its `PlanDecision`, the same shape approve and reject answer, and `ai` is
  where an AI draft came from (3.7), or `null` for a scenario a person wrote.
- **`DELETE /api/scenarios/{scenario_id}`** deletes a scenario that has never been run, with its test
  cases and configuration, whatever its approval status, and answers **204** with no body. That frees
  a rejected draft's `scenario_id` to be saved again. A scenario with runs gets **409**
  (`{"detail": "Scenario scn-ssh-password-auth-check has 2 runs, so it can't be deleted"}`) and
  nothing is deleted, so every run keeps the scenario it ran.

### Running a saved scenario

**`POST /api/scenarios/{scenario_id}/runs`** (5.5.4) starts a run of an approved scenario, for the
Run button on a scenario's page. It takes a `scenario_id`, never a `scenario_name`. With no body,
the run has the scenario's own settings.

A `RunSettings` body (5.8.3), for Run with… on a scenario's page, gives this run another target
template, profile or number of replicas: `{"target_template": "linux-ssh", "profile": "lab", "replicas": 2}`.
`target_template` is one of the target types (1.8.1), which `GET /api/scenarios/schema` lists under
`target_template`; any other gets **422** naming them
(`Unknown target template 'linux-hardened'; expected one of: linux-basic, linux-ssh`). `profile` is
`baseline`, `default` (the same as baseline) or `lab`, and `replicas` a whole number from 1 to 5.
Leave any of them out, or send null, to keep the scenario's own. Anything else, including a
`tool_image`, gets **422** and creates nothing: the tool image is part of what was approved, so a run
always has the scenario's. The run's `target_template` is the one it's built as, as
`scripts/run_scenario.py --target` gives it, and its `environment_config` shows the profile and
replicas it ran with (4.5.1), and the scenario's other settings. The scenario keeps its own template.

It creates the run with `build_test_plan`, as `scripts/run_scenario.py` does, and answers **201**
with the new run as a `RunSummary`: `pending`, with no times yet. It doesn't wait for the run's
environment. [The run pipeline](#the-run-pipeline) carries the run out in the background, so read
`GET /api/runs/{run_id}` to follow it.

- A scenario that is waiting for approval or rejected gets **409**
  (`{"detail": "Scenario scn-ai-draft-0001 is waiting for approval; only approved scenarios can be run"}`).
  So does one whose settings can't be used for a run, for example a `replicas` that isn't a number.
  Nothing is created.
- An environment that can't be created or started isn't a refusal, because the answer has already
  gone out. The run ends as `error`, and its `error_reason` says why.
- Each request creates a run of its own, and nothing limits how many run at once.

**`POST /api/scenarios/{scenario_id}/runs/compare`** (5.8.4) runs an approved scenario once with each
of several settings, to compare the runs: `{"settings": [{"profile": "baseline"}, {"profile": "lab"}]}`.
Each is a `RunSettings`, as above, in the order to run them. It answers **201** with `RunsToCompare`:
`{"runs": [...]}`, every new run as a `RunSummary`, all `pending`, in the same order.

- It takes 2 to 4 settings. Fewer or more get **422**, and so do two that give the same environment
  once the scenario's own settings fill in what's left out: the same target template, the same
  profile configuration for that target type (`default` and `baseline` are the same profile) and the
  same replicas (`{"detail": "Settings 1 and 2 give the same environment (linux-basic, the default profile with 1 target), so nothing was run. Choose settings that differ."}`).
  One profile on two target types is two environments, so
  `{"settings": [{"target_template": "linux-basic"}, {"target_template": "linux-ssh"}]}` compares the
  scenario on both. The scenario is checked as for one run (404, 409), and either every run is
  created or none is.
- The runs are carried out one after another (`start_pipelines_in_turn`), so only one of them has an
  environment at a time: targets have no resource limits yet (1.7). Each is carried out as one run is,
  once the one before it has ended and its environment is removed.
- A run that's no longer pending when its turn comes, because an operator killed it or OCMER stopped
  it, is skipped, and the rest still run.
- Every run has the run time limit (5.14.4) from when it was created, so the last one's wait for the
  others counts toward it.

The dashboard's comparison page (5.8.1) shows the runs side by side, at
`/runs/compare?runs=<run_id>,<run_id>`, by test case and by each test case's `steps`. Each run is
headed by its `target_template` and its profile, replicas and tool image, and the ones that differ
between the runs are marked. It needs no endpoint of its own: it reads each run with
`GET /api/runs/{run_id}`.

## Ranges

The System page (5.11) shows every range, so an operator can spot environments that were left
behind. The ranges come from the lifecycle (1.2): every entry in the range registry
(`data/ranges.json`) and every container whose Compose project starts with `ocmer-`. These
endpoints only read, and never change a range.

A range's `status` (`RangeStatus`) is `running`, `created`, `stopped`, `partial` when container
states are mixed or the network is there without containers, or `missing` when it's in the registry
but its containers and network are gone. A range is matched to a run by ID, as a run's range has
the run's ID as its `range_id`, so `run_id` and `run_status` are null when no run has that ID.

`flag` says why a range needs attention, and is null when it doesn't:

| Range | Its run | `flag` |
|---|---|---|
| `status` is `running` | `running` | null |
| Any other `status` | `running` | Its run is running, but this environment's status is `stopped`. |
| Any | `pending` | null: it hasn't started, so its environment may not be up yet |
| Any | Finished | Its run has finished (`failed`), but this environment still exists. |
| ID starts with `run-` | No run record | Named like a run's environment, but no run has this ID. |
| Any other ID | No run record | null: it was made by hand, for example with `create_range.py` |
| `status` is `missing` | Finished or no record | null: nothing is left to clean up |

For now every range made with `create_run_environment.py` is flagged, because the Testing Center
hasn't started creating run records for them. A `missing` range stays listed until its registry
entry is removed by hand, because `destroy` answers "not found" without removing it.

`GET /api/ranges/{range_id}` adds the range's containers and network, and its times from the registry.
For a running range it also has `cpu_percent` and `memory_mb`, its current use from
`collect_resource_sample` (4.2). They're added up across the containers, so CPU can exceed 100 (100
is one core), as with a run's peaks. They're null when the range isn't running or couldn't be measured.
`docker stats` takes over a second, which is why the list doesn't have them. A malformed ID gets the
same 404 as an unknown one.

If Docker can't be reached, or stops responding (each lookup has a 10-second limit), or the backend
was started without Docker access (without the Docker socket mounted), the answer is **502** with a
fixed message, and the real error goes to the log.

## Scenario counts and AI planner status

The System page (5.11.3) also shows how many saved scenarios have each approval status, and whether
the AI planner can be used.

`GET /api/scenarios/approval-counts` answers with `approved`, `pending_approval` and `rejected`,
including 0 for a status no scenario has. It only reads.

`GET /api/ollama/status` is Epic 3's, and the dashboard uses it as it is. A 200 means Ollama answered,
so `connected` is true, and `model_available` says whether the configured `model` is installed. If
Ollama can't be reached the answer is **503**, if it takes longer than
`OCMER_OLLAMA_TIMEOUT_SECONDS` (10 by default) it's **504**, and if its model list isn't valid it's
**502**, each with a message in `detail`. It isn't in `openapi.json`, as its router's other endpoints
aren't the dashboard's.

## Questions settled by the scenario schema

This contract left two questions open. The scenario schema (2.1.1, `data/scenario.schema.json`)
answered both, without changing this contract.

- **Does a scenario name its target template?** Yes, exactly one `target_template`, as in the
  backlog, rather than the ERD's separate Scenario and Environment joined in a Test Plan. To test
  a capability on several environments, write one scenario per template, or vary
  `environment_config`. A run uses the scenario's template unless it's given another (1.8.1:
  `build_test_plan`'s `target_template`, `run_scenario.py --target`, or a `RunSettings` body's from
  Run with…, 5.8.3), and its `target_template` shows what it was built as.
- **Where is the capability under test recorded?** In the scenario's `vulnerability` (`id`,
  `name`, `version`). A run links to its scenario through `scenario_id`, so runs don't repeat
  these fields. The schema describes `version` as the version of the vulnerability definition or
  capability under test; comparing runs across exploit versions would need the exploit and its
  version as their own scenario field.

## Changing the contract

1. Edit `backend/src/ocmer/api/schemas/runs.py`, `ranges.py` or `saved_scenarios.py` (and
   `run_examples.py`, `range_examples.py` or `scenario_examples.py` next to them if an example changes).
2. Regenerate the schema and commit it: `cd backend && uv run python -m ocmer.api.openapi_export`

## Post-run summary contract (3.5.1)

`POST /api/runs/{run_id}/summary` generates a read-only report for runs
with status `passed`, `failed`, `killed`, or `error`.

### Summary inputs

The endpoint loads the same recorded run details as
`GET /api/runs/{run_id}`. Ollama receives the run status, duration,
counts grouped by `test_cases[].result`, cleanup status, peak CPU and
memory measurements, and whether `killed_at` was recorded. Null
measurements are unavailable.

The current implementation uses aggregate results. Recorded error
reasons, environment settings, per-case outcomes, and event context
remain open items from the ticket.

### Summary output

| Field | Type | Meaning |
| --- | --- | --- |
| `overview` | String | Brief description of how the run ended. |
| `test_findings` | Array of strings | Observations supported by the recorded outcome counts. |
| `cleanup_summary` | String | Recorded cleanup outcome or an indication that verification is unavailable. |
| `limitations` | Array of strings | Relevant gaps in the summary inputs. |

All four fields are required. The original run results remain available
if summary generation fails. The endpoint returns `409` for pending or
running records, `502` for an invalid model response, `503` when Ollama
is unreachable, and `504` when generation times out.

### Testing the summary

From the `backend` directory, run:

```powershell
uv run pytest tests/test_run_reporting.py -q
```

The tests use synthetic run records and a mocked generator. They cover
successful, failed, partial, and killed runs, as well as malformed
output, missing fields, an unfinished run, and an unavailable generator.
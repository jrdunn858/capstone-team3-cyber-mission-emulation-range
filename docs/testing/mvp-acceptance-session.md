# MVP acceptance session (5.6.6)

Every acceptance criterion of the operator dashboard's MVP stories (Epic 5: 5.1 to 5.6, 5.10, 5.11 and
5.14, with 5.5.2's criteria added on Nov 16), checked in the dashboard with real, integrated components.

- **When:** Nov 30, 2026, in the evening (ET).
- **What was tested:** main at 81bcd8f (after PRs 74 and 76), plus this PR's 5.6.5 changes.
- **Stack:** `compose.app.yaml` (5.6.5): PostgreSQL 17, the backend with this computer's Docker, and the
  dashboard's production build behind nginx, all checked through the dashboard's address. It ran under
  other names and ports than the dev stack's, so the dev stack wasn't touched. Real Docker
  environments, and the real AI planner (llama3.2:3b in Ollama).
- **Data:** a fresh database. Then the sample runs from `backend/scripts/seed_demo_runs.py`, for what a
  real run can't show yet: until 2.6.3 executes test cases, every real run ends as failed with its test
  cases not run.
- **Failure cases, set up on purpose:** the backend stopped; the backend without the Docker socket; Ollama
  out of reach; the backend restarted; a half-minute time limit.

## Result

| | Criteria |
|---|---|
| Pass | 91 of 93 (5 of them by automated tests, where the stack can't show them) |
| Not applicable yet | 1: 5.5.2's profile dropdown, until 2.6.1 lists the profiles |
| Not met as written | 1: 5.1.1's approvals, a process criterion |

**Found and fixed in this PR:**
- The System page listed the app stack itself as a range. The range lifecycle takes every Compose
  project named `ocmer-<id>` for a run's environment, and the stack was `ocmer-app`. It's now `ocmer`,
  and `test_app_compose.py` keeps it that way.
- With the backend stopped, nginx took about 6 seconds to answer 502, waiting on Docker's DNS. A
  1-second resolver timeout brought the dashboard's banner to about a second.
- "No ranges" couldn't be shown on this computer, which has a range it keeps. `SystemView.spec.ts` now
  covers it, along with Docker being out of reach.

**Observations, not failures:**
- Draft with AI: 2 of 3 tries got the model's known slip (it leaves out `scenario_format_version`), as
  on Nov 30 (2 of 11). The page says no draft was saved and that drafting again often works, and the
  retry worked. The drafting endpoint could fill in the format version itself.
- Starting a run takes about 2 seconds before its page opens. It's the backend's `POST .../runs`, with
  or without nginx in between.
- A run page doesn't update by itself (5.7.1, live updates, isn't built yet): Refresh shows a run's end.
- `demo-001`, an old stopped environment that isn't a run's, is on this computer's Docker, so the System
  page lists it.

## 5.1 Dashboard setup and API contract

| Task | Criterion | How it was checked | Result |
|---|---|---|---|
| 5.1.1 | When the contract is merged, the frontend and backend task owners have both approved the pull request. | PR 3, merged Oct 3, has no approvals recorded on GitHub. Josh merged it, and David owns both sides. | Not met as written (process) |
| 5.1.1 | When /docs is opened on the API server, every dashboard endpoint is listed with an example response. | `/docs` through the dashboard's address. All 17 endpoints the dashboard calls are listed: 16 with written examples, and `GET /api/ollama/status` with one generated from its schema. | Pass |
| 5.1.2 | When the dashboard runs in mock mode with no backend, every screen renders using fixture data. | Mock mode isn't part of the stack: the dashboard's tests (119 pass). | Pass (tests) |
| 5.1.3 | The app loads and navigates between the required routes. | Runs, Scenarios, New scenario, System and Help from the menu, and run, scenario and review pages from them. Reloading any page works. | Pass |
| 5.1.4 | When the API returns a 4xx or 5xx response, the client raises an error the UI can display. | 404: "Run not found". 502: the backend-down banner, and the failed kill's message. | Pass |
| 5.1.4 | When mock mode is on, no network requests are made but sample data is returned. | Not part of the stack: the dashboard's tests. | Pass (tests) |

## 5.2 Runs list

| Task | Criterion | How it was checked | Result |
|---|---|---|---|
| 5.2.1 | When three runs exist, the endpoint returns three summaries, newest first. | Six sample runs, newest first. | Pass |
| 5.2.1 | When no runs exist, it returns an empty list | Fresh database: `[]`. | Pass |
| 5.2.2 | When fetchRuns succeeds, the store holds the runs | The Runs page lists them. | Pass |
| 5.2.3 | When runs exist, each appears as a row with values matching the API. | Six rows. Run ID, scenario, template, status, start time and duration match `GET /api/runs`. | Pass |
| 5.2.3 | When I click a row, the Run Detail page for that run opens. | run-demo-0002's row opened its page. | Pass |
| 5.2.4 | When a run has each status, the matching label and color are shown. | Pending, Running, Passed, Failed, Killed and Error, each with its own badge. | Pass |
| 5.2.5 | When there are no runs, "No runs yet" is shown. | Fresh database. | Pass |
| 5.2.5 | When the API is unreachable, an error banner is shown and no table is displayed. | Backend stopped: "Could not reach the API server (502)…" within a second, and no rows. Try again recovered once it was back. | Pass |

## 5.3 Run detail

| Task | Criterion | How it was checked | Result |
|---|---|---|---|
| 5.3.1 | When a valid run ID is requested, all of its test cases and metrics are returned. | run-demo-0002: both test cases, peak CPU and memory, and the cleanup result. | Pass |
| 5.3.1 | When the run ID does not exist, status 404 is returned. | `GET /api/runs/run-does-not-exist`: 404. | Pass |
| 5.3.2 | When the run has events, they are returned in timestamp order. | run-demo-0002: four events, oldest first. | Pass |
| 5.3.2 | When the log file is missing, an empty list is returned instead of an error. | run-demo-0006 has no log: an empty list. | Pass |
| 5.3.3 | When fetchRun is called with an unknown ID, the store sets a not-found flag. | The "Run not found" page shows. | Pass |
| 5.3.4 | When I open a run, the header values match the API. | run-demo-0002: status, scenario, template, start, end and duration match. | Pass |
| 5.3.4 | When the run ID does not exist, a "Run not found" page with a link back to Runs is shown. | "Run not found", with All runs linking to Runs. | Pass |
| 5.3.5 | When a run has five test cases with two failures, five rows appear and exactly two are marked Fail. | The sample runs have two test cases each: one row per test case, and only the failed one marked Fail. run-demo-0003 marks Error and Not run. | Pass |
| 5.3.6 | When cleanup failed, the cleanup indicator shows Failed in red. | run-demo-0003: Failed in red, with what was left. | Pass |
| 5.3.6 | When a metric was not recorded, "Not recorded" is shown instead of 0. | run-demo-0003: peak CPU and memory say "Not recorded". | Pass |
| 5.3.7 | When events exist, they appear oldest first with timestamps. | run-demo-0002 and run-demo-0004. | Pass |
| 5.3.7 | When there are no events, "No events recorded" is shown. | run-demo-0006. | Pass |

## 5.4 Kill switch

| Task | Criterion | How it was checked | Result |
|---|---|---|---|
| 5.4.1 | When called on an active run, the run stops and its status becomes Killed within 10 seconds. | A run with a running environment: Killed 0.8 seconds after confirming. Its environment was removed and the cleanup verified. | Pass |
| 5.4.1 | When called on a completed run, status 409 is returned and nothing changes. | run-demo-0001: 409, still passed. | Pass |
| 5.4.1 | When called with an unknown run ID, status 404 is returned. | 404. | Pass |
| 5.4.2 | When I click Kill and confirm, the kill request is sent. | One `POST …/kill`, answered 202. | Pass |
| 5.4.2 | When I cancel the dialog, no request is sent and the run continues. | No kill request, and the run stayed pending. | Pass |
| 5.4.2 | When the run has completed, the button is not shown. | Finished and killed runs have no Kill run button. | Pass |
| 5.4.3 | When the kill request fails, an error message appears and the run stays marked active. | Backend without Docker: "The run's environment couldn't be reached, so the run wasn't stopped…". The run stayed Running, with Kill run still offered. | Pass |
| 5.4.3 | When a run was killed, results up to the termination and the termination record are shown. | Who, when and why. A test case passed before the kill stays Pass, and the rest are Not run. | Pass |
| 5.4.4 | When the backend container is started with the Docker socket mounted, it can create and destroy a range with the range lifecycle while the server runs as a non-root user. | The stack's backend gives the socket's group to its non-root user, then created and removed environments for runs, and with `create_range.py` and `destroy_range.py`. | Pass |
| 5.4.4 | When it is started without the socket, the API runs as before. | Without the socket: runs, scenarios and counts work, and ranges and kills answer 502. | Pass |

## 5.5 Scenario builder and plan approval

| Task | Criterion | How it was checked | Result |
|---|---|---|---|
| 5.5.1 | When an invalid scenario is posted, status 422 lists the invalid fields. | An ID with spaces and a blank action: 422 naming `scenario_id` and `test_cases[0].action`. | Pass |
| 5.5.1 | When a plan is rejected, it cannot be run. | After the rejection: no Run, and `POST …/runs` answers 409. | Pass |
| 5.5.2 | When a required field is empty, Submit is disabled and the field shows an error. | Scenario ID emptied: "Required.", and Save scenario disabled. | Pass |
| 5.5.2 | When the form is valid and submitted, the scenario is saved and appears in the scenario list. | Started from an example, with an ID and name: saved as approved, its page opened, and it's in the list. | Pass |
| 5.5.2 | When a user opens the form, Target template is a dropdown of the templates the save check accepts. | `linux-basic`, the only template the save check accepts. | Pass |
| 5.5.2 | When the format lists the allowed profiles (2.6.1), profile is a dropdown, and other settings can still be added. | The format doesn't list the profiles yet. | Not applicable yet |
| 5.5.2 | When a user picks a scenario under "Start from an example", the form fills with it, ready to change. | The multi-step audit example filled the settings and three test cases, and left the ID and name to fill in. | Pass |
| 5.5.2 | When a user picks one of the AI's supported goals and asks for a draft, the draft opens on the review page, waiting for approval. The form's own save is never used for it. | With the real AI planner, a draft for "Verify that the target data directory exists" opened on its review page, waiting for approval. See the observations above. | Pass |
| 5.5.3 | When I reject a plan, it is not run and the rejection is logged. | Rejected with a reason. Its page shows who rejected it, when and why, and it can't be run. | Pass |
| 5.5.4 | When I select Run on an approved scenario, a run record is created and its run detail page opens. | Its page opened. The run went pending, running, failed, and its cleanup was verified. | Pass |
| 5.5.4 | When a scenario is waiting for approval or rejected, Run isn't offered, and the API refuses to start it. | Waiting: only Review, and 409. Rejected: neither, and 409. | Pass |
| 5.5.4 | When the run can't be started, an error message appears and no run is left active. | Backend without Docker: the run ended as error with "The environment couldn't be created: … Cannot connect to the Docker daemon". | Pass |
| 5.5.5 | When scenarios are saved, the list returns each one's ID, name, target template, approval status and number of runs, and can be filtered by approval status. | `GET /api/scenarios`, and with `approval_status=approved`. | Pass |
| 5.5.5 | When a scenario ID is requested, its environment settings, test cases and approval decision are returned. | `GET /api/scenarios/scn-demo-a`. | Pass |
| 5.5.5 | When the scenario ID doesn't exist, status 404 is returned. | 404. | Pass |
| 5.5.5 | When a scenario has no runs, it can be deleted, so a rejected draft's ID can be used again. | Through the API, since the dashboard has no Delete. Deleting answered 204, and the rejected draft's ID was saved again. | Pass |
| 5.5.5 | When a scenario has runs, deleting it is refused with status 409, and its runs stay as they are. | 409, and its runs were kept. | Pass |
| 5.5.6 | When I open Scenarios, each saved scenario shows its name, ID, target template, approval status and number of runs. | Each row matches the API. | Pass |
| 5.5.6 | When I select a scenario, I see its settings and test cases, with Review or Run as its status allows. | Approved: Run. Waiting: Review. | Pass |
| 5.5.6 | When I click a count on the System page, Scenarios opens filtered to that status. | "Waiting for approval" opened Scenarios showing only those. | Pass |
| 5.5.6 | When there are no scenarios, the page says so and links to New scenario. | Fresh database: "No saved scenarios yet", linking to New scenario. | Pass |

## 5.6 Testing, integration and deployment

| Task | Criterion | How it was checked | Result |
|---|---|---|---|
| 5.6.1 | When `npm test` runs, all tests pass, including API-error and unknown-run cases. | 119 pass on this branch. | Pass |
| 5.6.2 | When the test suite runs, every dashboard endpoint has at least one success and one failure test, and all pass. | Mapped in PR 75. 1,191 backend tests pass on this branch. | Pass |
| 5.6.3 | When a pull request breaks a unit test or the build, CI fails. | The Dashboard workflow. In PR 75, deliberate breaks failed each step. | Pass |
| 5.6.4 | When a run is started, it appears in the dashboard | Runs started from Run and from the command line appear on Runs. | Pass |
| 5.6.5 | When the stack is started with docker compose up, the dashboard is reachable in the browser. | This session. | Pass |
| 5.6.5 | When the dashboard makes an API request, it reaches the backend container. | Every check went through the dashboard's address. | Pass |

## 5.10 In-app help

| Task | Criterion | How it was checked | Result |
|---|---|---|---|
| 5.10.1 | When I open Help, a diagram shows a simple test from the user's side: write a scenario, approve the plan, start a run, watch the run and review the results, plus stopping a run and repeating to compare. | The five steps, the stop bar and the repeat loop. | Pass |
| 5.10.1 | Each step has a short description and is marked Available, Not in dashboard yet or Pending. | Each step has a caption and a status: today Available or Partly available, since every step is in the dashboard. | Pass |
| 5.10.1 | An available step links to its dashboard page, and a step that isn't in the dashboard yet says how to do it for now. | Each step opens its page, and "For now" notes say what to do meanwhile. | Pass |

## 5.11 System status

| Task | Criterion | How it was checked | Result |
|---|---|---|---|
| 5.11.1 | When ranges exist, the list returns each one's ID, status, number of containers and profile, plus its run's ID and status if it has a run. | Four ranges, among them a running run's. | Pass |
| 5.11.1 | When a range belongs to a run that has finished, or is named as a run but has no run record, it is flagged with the reason. | A finished run's range and one with no run: each flagged with its reason. | Pass |
| 5.11.1 | When a range ID is requested, its container states and network are returned, with current CPU and memory if it's running. | The running run's range. | Pass |
| 5.11.1 | When the range ID does not exist, status 404 is returned. | 404. | Pass |
| 5.11.1 | When Docker can't be reached, status 502 is returned with a message, without waiting indefinitely. | 502 with the message, in 27 ms. | Pass |
| 5.11.1 | The endpoints never change a range. | Reads only. The ranges were as they were. | Pass |
| 5.11.2 | When I open System, each range shows its status, containers and profile, with a link to its run if it has one. | Four rows, with links to the runs. | Pass |
| 5.11.2 | When a range is flagged, the table shows that and why. | Both flags, with their reasons. | Pass |
| 5.11.2 | When I select a range, its container states and network appear, with current CPU and memory if it's running. | The running range's details. | Pass |
| 5.11.2 | When there are no ranges, the page says so. | This computer always has a range. Covered by `SystemView.spec.ts`. | Pass (tests) |
| 5.11.2 | When Docker can't be reached, an error message appears and the page stays usable. | Backend without Docker: the message, with the AI and scenario panels still working. Also in `SystemView.spec.ts`. | Pass |
| 5.11.2 | Nothing on the page can change a range. | Its only button is Refresh. | Pass |
| 5.11.3 | When Ollama is running, a panel shows it's available and whether the configured model is installed. | "llama3.2:3b is installed." | Pass |
| 5.11.3 | When Ollama can't be reached, the panel says so and the rest of the page still works. | "Could not connect to the Ollama service.", with how to fix it. | Pass |
| 5.11.3 | A panel shows how many saved scenarios are approved, waiting for approval and rejected. | The counts, each a link. | Pass |

## 5.14 Run pipeline

| Task | Criterion | How it was checked | Result |
|---|---|---|---|
| 5.14.1 | When an approved scenario is started, a run is created, and an environment is created and started under the run's ID. | Run: the run's environment came up under its ID. | Pass |
| 5.14.1 | When the environment is up, the run becomes running. | Seen running. | Pass |
| 5.14.1 | When the pipeline ends, the run's final status is recorded and its environment is torn down. | Failed, with nothing left. | Pass |
| 5.14.1 | When the environment can't be created or started, the run ends as error with the reason, and nothing is left behind. | Backend without Docker: error with the reason. | Pass |
| 5.14.1 | When teardown finishes, `verify_teardown`'s result is saved as the run's cleanup result. | Verified on every run that had Docker. | Pass |
| 5.14.2 | When a run is active, its CPU and memory are sampled, and its peaks are recorded on the run. | Peaks on the real runs. | Pass |
| 5.14.2 | When a sample can't be taken, the run continues and the measurement stays as recorded so far. | The backend's tests, since it can't be caused on demand. | Pass (tests) |
| 5.14.3 | When a kill is requested during a run, the pipeline stops before the next step and leaves the kill record as it is. | A kill 2.1 seconds into a run, while running. The run ended killed, with the operator's record, and the pipeline logged that it stopped. | Pass |
| 5.14.3 | When a run is killed, the results so far are kept, and test cases that hadn't run are recorded as not run. | Not run. | Pass |
| 5.14.3 | When a step is in progress at the time of the kill, it's ended within the kill's time limit. | The backend's tests, since real runs have no steps until 2.6.3. | Pass (tests) |
| 5.14.4 | When a run passes its time limit, it's stopped and ends as error with the reason, and its environment is torn down. | With a half-minute limit, a stuck run was stopped after 33 seconds with the time-limit reason, and its environment was removed. | Pass |
| 5.14.4 | When the backend restarts, any run it was executing ends as error with the reason, and its environment is torn down. | A restart stopped two runs with the restart reason, one of them with a running environment, which was removed. While Docker was out of reach they stayed active, as designed. | Pass |

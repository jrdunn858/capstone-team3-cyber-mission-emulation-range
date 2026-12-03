# capstone-team3-cyber-mission-emulation-range

OCMER (Offensive Cyber Mission Emulation Range) tests offensive cyber tools safely. You describe a
test as a scenario, OCMER runs it on fresh, isolated targets in Docker, and you review what
happened. An AI model on your own computer can draft scenarios for you.

## Quick Start

The quickest way to run all of OCMER on one computer: the backend (the API and its database), the
frontend (the dashboard, in your browser) and the AI (a model that Ollama runs).

### What you need

- [Docker Desktop](https://docs.docker.com/desktop/), running.
- [Ollama](https://ollama.com/download), for the AI. It runs in the background once it's installed.
  Only Draft with AI needs it, and everything else works without it.
- PowerShell, which Windows comes with. The start-up script is written for it.

### Start it

Clone this repository, open PowerShell in its folder, and run:

```powershell
ollama pull llama3.2:3b    # the AI's model, about 2 GB, downloaded once
./run-backend.ps1          # builds and starts the database, the backend and the dashboard in Docker
```

The first start is the slow one, since Docker downloads and builds what it needs. When the script
finishes, it prints where everything is:

- the dashboard, at <http://localhost:8080>
- the API docs, at <http://127.0.0.1:8000/docs>

Both can be reached from this computer only, since OCMER has no sign-in yet.

To check the AI, open **System** in the dashboard's menu. The AI planner panel says **Available**
when Ollama is running and has the model.

### Try it

Have the AI draft a scenario, then approve it, run it and read the results:

1. In the dashboard, open **New scenario**. Under **Draft with AI**, choose the goal **Verify that
   the target runs Ubuntu 24.04** and select **Draft with AI**. Drafting takes from a few seconds to
   a minute or two, and then the draft opens for review. If the page says the AI's answer couldn't
   be used, select **Draft with AI** again.
2. Read the draft. It has one test case, with the command that checks it (`cat /etc/os-release`)
   and the text the command's output must contain. An AI draft can't be run until a person approves
   it, so select **Approve**.
3. On the scenario's page, select **Run**. OCMER starts a new, isolated Linux target for the run,
   carries out the command in it, and removes the target when the run ends.
4. On the run's page, select **Refresh** until the status is **Passed**, which takes about 15
   seconds. The page shows the test case's result with the command's output, the run's peak CPU and
   memory, whether the cleanup left anything behind, and a log of every command that ran.

Without Ollama, write the scenario yourself in place of steps 1 and 2. On the New scenario page,
choose **Multi-step Linux target configuration audit** under **Start from an example**, type an ID
and a name for it, and select **Save scenario**. A scenario you write is approved as it's saved.

More to try:

- **Compare two settings.** Save the example scenario as above. On its page, select **Run with…**,
  then **Add settings**, then **Run each and compare**. It runs once with the lab profile and once
  with baseline. Select **Refresh** on the comparison until both runs have ended: the last test
  case passes with lab and fails with baseline.
- **See how it fits together.** **Help** in the menu shows the whole workflow, what isn't built
  yet, and what OCMER's terms mean.
- **Fill the Runs list.** [Sample runs](#sample-runs) adds a run in every status, including killed
  and error.

### Stop it

```powershell
docker compose -f compose.app.yaml down
```

Your scenarios and runs stay in the database for the next start.

### If something goes wrong

- **PowerShell says "running scripts is disabled on this system":** run
  `Set-ExecutionPolicy -Scope Process -ExecutionPolicy RemoteSigned`, then the script again. The
  setting lasts until you close that PowerShell window.
- **"port is already allocated":** something else on this computer uses port 8000 or 8080. Start
  on other ports with `./run-backend.ps1 -Port 8001 -DashboardPort 8081`.
- **Draft with AI says the AI isn't running, or keeps failing:** the AI planner panel on the System
  page shows whether Ollama is running and has the model, and what to do if not.

The rest of this README covers each part in detail: the [backend](#backend-api), the
[dashboard](#dashboard) and the [AI](#ollama-integration).

## Config Instructions

### How to build the docker image

Start Docker Desktop application

[Docker Link](https://docs.docker.com/desktop/)

$ ./build.ps1

This builds the image of each target type: `ocmer-linux-target` (linux-basic) and
`ocmer-linux-ssh-target` (linux-ssh, built on the first). The range lifecycle also builds a
type's image when it's missing, the first time a range of that type is created.

### How to start any number of containers

$ ./scale.ps1

Then, enter the number of containers you want running. This will go through the compose file and create the specified number of containers. If you want to increase the number of containers running, enter the above command again into your terminal with the total number of containers you wish to run. This will not touch any currently running containers.

Copy the .env.example file into both YOUR LOCAL .env and .env.lab files. Each section of the example file is marked accordingly.

### Stopping running containers

To reduce the number of running containers, enter the command

$ ./scale.ps1

and reduce the number from the original. This will not touch any other running containers, but will stop the most recently created one. If you wish to stop a specific container, use the command:

$ docker rm -f [CONTAINER NAME HERE]

I recommend using this command over doing this operation through the scale.ps1 script, since scale.ps1 automatically removes the most recently created container(s) or the container(s) with the highest numbered label(s).

### How to stop all running containers and the network

$ ./exit.ps1

You cannot stop the network through any other commands listed in this document other than the exit.ps1 script.
- $ ./exit.ps1

## Range Environments (from code)

Target environments (ranges) can be created programmatically from a target
template, without running Docker commands by hand. Each range gets its
own Compose project (`ocmer-<range_id>`) and its own internal network, so
ranges are isolated from each other and from the manual `scale.ps1` workflow.

From the `backend/` directory (requires [uv](https://docs.astral.sh/uv/)):

```bash
uv run python scripts/create_range.py range-001 --replicas 3
uv run python scripts/create_range.py range-002 --profile lab --replicas 2
uv run python scripts/create_range.py range-003 --tool-image alpine:3.20
uv run python scripts/create_range.py range-004 --target linux-ssh --profile lab
```

### Target types (1.8)

A scenario's `target_template` is its target type, which says what kind of
machine its targets are. Each type is an entry in
`backend/src/ocmer/services/target_types.py`: its image and the folder under
`docker/` it's built from, its config folder (one folder for each profile),
the Compose service its targets are, and what they can do. The range
lifecycle, the step runner and the Scenario Janitor read the type, so none of
them is written for one kind of target. Something a type can't do, such as a
tool container next to it, is refused before anything is created, saying which
types can.

| Type | Targets | baseline | lab |
|---|---|---|---|
| `linux-basic` | Ubuntu 24.04 with everyday Linux commands and ping (`docker/linux`) | `config/default` | `config/lab`: the lab target.conf |
| `linux-ssh` | The same with an OpenSSH server on port 22 (`docker/linux-ssh`) | `config/linux-ssh/default`: password login off | `config/linux-ssh/lab`: password login on |

Every type has the same profiles, so the scenario format doesn't change with
the type; what a profile changes is the type's. The same scenario can be run
as another type, or with another profile, and the run records what it ran
with. Save the SSH example first (it's saved approved). Save it from
`data/examples/valid/`: `data/scenario.example.json` has the same scenario ID,
but it's an older linux-basic copy with no steps, kept as the tests' fixture.

```bash
uv run python scripts/load_scenario.py ../data/examples/valid/ssh-password-auth.json --save
uv run python scripts/run_scenario.py scn-ssh-password-auth-check --pipeline
uv run python scripts/run_scenario.py scn-ssh-password-auth-check --profile lab --pipeline
uv run python scripts/run_scenario.py scn-ssh-password-auth-check --target linux-basic --pipeline
```

The SSH example (`data/examples/valid/ssh-password-auth.json`) passes with
baseline. With lab its first two test cases fail, and on linux-basic, which
has no SSH server, all three do.

To add a type:

- a folder under `docker/` with its Dockerfile;
- a config folder with a folder for each profile, each with its
  `baseline/manifest.json` for the Scenario Janitor;
- its entry in `TARGET_TYPES`;
- a migration that adds its `target_templates` row. A test checks that the
  table and the catalog match.

These assume the type's targets are the `linux-target` Compose service, as
every type's are today. A type with a service of its own also needs that
service in `compose.yaml` and the environment collector's container-name
pattern (`environment_collection.py`) widened.
`Documentation/1.8-Generic-Target-Template.md` has the whole recipe.

The SSH server's targets reach only their own range: nothing is published to
this computer, and the network has no internet.

`--tool-image` (2.6.2) adds a tool container from any Docker image, on the
range's internal network next to its targets. Docker downloads the image if
this computer doesn't have it. A scenario names one with
`environment_config.tool_image`; see "The tool container" in
`docs/api/dashboard-api.md`.

Containers are created but not started, per the lifecycle contract. Start a
created or stopped environment with:

```bash
uv run python scripts/start_range.py range-001
```

After a successful start, the script runs a network health check — every
pair of running containers is pinged over the range network to verify they
can communicate (skipped when fewer than two containers run) — and reports
it as a `network_health` event in `data/lifecycle.log`. A failed check
names each pair that could not communicate and exits nonzero.

Stop a running environment while preserving its containers for restart with:

```bash
uv run python scripts/stop_range.py range-001
```

Destroy an environment, removing its containers and network (irreversible),
with:

```bash
uv run python scripts/destroy_range.py range-001
```

Kill an environment instantly instead — the kill switch's environment half
(story 1.5): force-removes containers and network with no stop step, reports
any residue instead of failing on it, exit 0 even when leftovers were found
— where `destroy_range.py` is the graceful shutdown, this is the instant
delete button. Residue it leaves behind is then removed by the normal
teardown (`destroy`) automatically (task 1.5.4); only when that can't remove
it either does the output say so and name the `destroy_range.py` command. Repeated
kills are safe (1.5.6): killing an already-killed environment is a no-op (`"killed"`,
nothing to remove, exit 0), and a second `POST /api/runs/{run_id}/kill` answers
409 without tearing down again:

```bash
uv run python scripts/kill_run.py run-20261030-141530-123456 --reason "operator halted the test"
```

See [1.5-Killswitch.md](Documentation/1.5-Killswitch.md).

Reset an environment to its starting state — running targets are stopped
gracefully, then the environment is torn down and recreated with its
original configuration (profile, replica count). The recreated
environment is a clean baseline: changes made inside the old targets
(e.g. files in `/target-data`) do not survive. Use `--create` (the
default) to leave targets created but not started, or `--start` to start
the recreated targets — with:

```bash
uv run python scripts/reset_range.py range-001 --create
uv run python scripts/reset_range.py range-001 --start
```

With `--start`, the script then runs the same network health check as
`start_range.py` (every pair of running containers pinged over the range
network, skipped when fewer than two run) and reports it as a
`network_health` event in `data/lifecycle.log`; a failed check names
each pair that could not communicate and exits nonzero.

Create a *run's* environment, keyed by run ID (task 1.4.2) — every
resource is named and labeled with the run key
(`ocmer-<run_key>-linux-target-<n>`, `ocmer-<run_key>-network`, project
label `ocmer-<run_key>`), so a run's resources can be enumerated and
torn down by that ID alone. A run key is generated for you (same format
the run record in the database assigns), or pass `--run-key` (must
start with `run-`). These make no run record, so the System page flags the
environment as a run's without one; `run_scenario.py` makes a recorded run.
`--target` builds it as another target type:

```bash
uv run python scripts/create_run_environment.py --replicas 2
uv run python scripts/create_run_environment.py --run-key run-20261030-141530-123456 --start
uv run python scripts/create_run_environment.py --target linux-ssh --start
```

All other environment scripts accept the run key in place of a range ID
(`range_status.py`, `stop_range.py`, `reset_range.py`,
`destroy_range.py`, `kill_run.py`), since a run's environment is a range whose ID is
the run key.

After a teardown, check that no containers or networks were left
behind (tasks 1.4.3/1.4.4) — the check reports leftovers (a partially
failed destroy, drift, or a stray) without removing anything, and exits
nonzero when it finds them — with:

```bash
uv run python scripts/verify_teardown.py range-001
```

Check whether a running environment still matches its baseline (story
1.6, task 1.6.3) — read-only checks inside each target (managed files
against the profile's baseline copies in
`config/<profile>/baseline/`, the copied profile config against
`config/<profile>/`, declared and stray processes, scenario artifact
patterns, and anything else changed since the image); it reports the
differences without changing anything, exits 0 when clean, 1 when not
and 2 when the check can't be made — with:

```bash
uv run python scripts/verify_baseline.py range-001
```

Clean a dirty environment back to its baseline in place (story 1.6,
tasks 1.6.4–1.6.9) — kills every process the baseline doesn't declare as
running, deletes scenario artifacts, restores modified or missing
managed files and profile config from the host's copies, and starts the
processes the baseline declares as running when they're missing; the same
containers keep running (same IDs), which makes it the fast, routine
counterpart of `reset_range.py`. Verification is the final phase: the
report's `verified` (and its `verification` section, the same checks as
`verify_baseline.py`) says whether the cleanup succeeded. Idempotent,
every action confirmed by looking again; exits 0 when cleaned and
verified clean, 1 when an action failed (a step Docker refused
included) or checks still fail after the cleanup (recovery options
printed on stderr; stdout is only the JSON report) and 2 when the
cleanup can't be made. Every action is logged to the janitor's trail,
`data/lifecycle.log`, as it's made, with every check that still fails
and the outcome — with:

```bash
uv run python scripts/cleanup_range.py range-001
```

A run's environment (a `run-…` ID) is only cleaned once its run has
ended, since the cleanup would kill the run's steps: it asks the
database and refuses (exit 2) while the run is pending or running, or
when it can't ask. The database is reachable from the backend
container:

```bash
docker exec ocmer-backend docker-entrypoint.sh python /repo/backend/scripts/cleanup_range.py <run_id>
```

See [1.6-Scenario-Janitor.md](Documentation/1.6-Scenario-Janitor.md).

Show the active environment and its resources with:

```bash
uv run python scripts/range_status.py range-001    # one range, full report
uv run python scripts/range_status.py              # every range, active marked
```

Show a range's containers and network with:

```powershell
docker compose -p ocmer-range-001 ps -a
docker network inspect ocmer-range-001-network
```

Show a started range's running containers with:

```powershell
docker ps --filter label=com.docker.compose.project=ocmer-range-001
```

Show a stopped range's preserved containers with:

```powershell
docker ps -a --filter label=com.docker.compose.project=ocmer-range-001
```

See [Documentation/1.2-API-Interfacing.md](Documentation/1.2-API-Interfacing.md)
for the lifecycle contract, naming scheme, and error behavior.

### Lifecycle Logging Information

All lifecycle events made through the above commands and their errors/warnings are logged in data/lifecycle.log

To clear this use the command:

```powershell
Clear-Content data/lifecycle.log
```

To remove one entry use:

```powershell
Remove-Item data/lifecycle.log
```

## Backend API

### Run the backend (preferred)

With Docker Desktop running, from the repository root:

```powershell
./run-backend.ps1                           # build and start: the dashboard at http://localhost:8080, API docs at http://127.0.0.1:8000/docs
docker compose -f compose.app.yaml down     # stop it
```

The script starts what `compose.app.yaml` describes: PostgreSQL, the backend and the dashboard, each
in its own container (5.6.5). The backend runs with access to this computer's Docker, so the range
lifecycle (1.2) can create and manage target environments ("Docker outside of Docker": they appear
in `docker ps` here). It creates its database and runs the migrations when it starts. The dashboard
container serves the dashboard's production build with nginx, which forwards `/api` to the backend.
The script also builds the target image if it's missing, and waits until everything answers.

Options:
- `-Port 8001`: a different port for the API.
- `-DashboardPort 8081`: a different port for the dashboard.
- `-Foreground`: logs in this terminal; Ctrl+C stops it.
- `-NoBuild`: skip rebuilding the images.

The API and the dashboard are published on `127.0.0.1` only. With Docker access, the backend can
control every container on this computer, and the API has no sign-in yet.

To work on the dashboard with its dev server, run `npm run dev:api` in `dashboard/` (see
[Dashboard](#dashboard)). It uses this backend, on port 8000.

The first time the script runs after an older version of it, it removes the `ocmer-backend` and
`ocmer-postgres` containers that version started, since Docker Compose can't take them over. The
database is kept.

#### The database

PostgreSQL runs in the `ocmer-postgres` container. Its data is kept in the `ocmer-pgdata` volume,
also when the stack is stopped. It isn't published on this computer: only the backend reaches it,
on the stack's private network, so it needs no password. To start over with an empty database:

```powershell
docker compose -f compose.app.yaml down
docker volume rm ocmer-pgdata
```

`docker compose -f compose.app.yaml down -v` deletes the database too.

#### Sample runs

To fill the runs list with one run in each status, so the dashboard has something to show:

```powershell
docker exec ocmer-backend docker-entrypoint.sh python /repo/backend/scripts/seed_demo_runs.py
```

Running it again replaces the sample runs (their IDs start with `run-demo-`) and leaves other runs
alone. They have test case results, measurements, cleanup results and attacker events.
The script also saves `scn-demo-draft`, a scenario waiting for approval as an AI draft would be.
Approve or reject it in the dashboard: open it from the Scenarios page and select **Review**. Or use
`POST /api/scenarios/{scenario_id}/approve` or `/reject` at <http://127.0.0.1:8000/docs>. Running the
script again puts it back to waiting.
In Git Bash, start the command with `MSYS_NO_PATHCONV=1`, or Git Bash turns `/repo/...` into a
Windows path and the script isn't found.

The sample runs have no environments, so killing one has nothing to tear down. To try the kill
switch on a real one, create and start an environment for the running sample run, then kill
`run-demo-0005` from its page in the dashboard:

```powershell
docker exec ocmer-backend docker-entrypoint.sh python /repo/backend/scripts/create_range.py run-demo-0005
docker exec ocmer-backend docker-entrypoint.sh python /repo/backend/scripts/start_range.py run-demo-0005
```

#### A real run

To run a saved, approved scenario from start to finish, select **Run** on its page in the dashboard
(<http://localhost:8080>, then Scenarios), which opens the new run. Or from the command line, for
example with one of the sample scenarios:

```powershell
docker exec ocmer-backend docker-entrypoint.sh python /repo/backend/scripts/run_scenario.py scn-demo-a --pipeline
```

The run pipeline (5.14.1) creates the run and its environment, starts the environment, finishes the
run, removes the environment and records the cleanup check. While the environment is up it measures
the run's peak CPU and memory (5.14.2). The run shows in the dashboard meanwhile (its page has a
Refresh button), and the command prints it when it's over. Killing the run from its page stops the
pipeline too (5.14.3). It carries out each test case's steps in its target or tool container
(2.6.3) and records each result, what was observed and every command; a test case with no steps
is recorded as not run. Without `--pipeline` the command
stops once the environment is created, and leaves it there.

#### Without the script

The same thing with Docker Compose, from the repository root (run `./build.ps1` once first for the
target image):

```powershell
docker compose -f compose.app.yaml up -d --build --wait
```

What `compose.app.yaml` gives the backend:
- The Docker socket gives the container this computer's Docker.
- The `/repo` mounts let the lifecycle find `compose.yaml` and share its registry and log with
  `backend/scripts`.
- The database URL points at the `postgres` service, which the backend waits for.
- The Ollama URL points at Ollama on this computer.

For the API only, without Docker access, start the backend without the socket and the two `/repo`
mounts: for example, with a second Compose file whose `backend` service has `volumes: !reset []`.

#### Troubleshooting

- **"can't be used by a non-root user" in the log:** the Docker socket's group isn't allowed to
  write to it. Use a Docker socket proxy rather than running the backend as root.
- **"port is already allocated":** something else uses port 8000 or 8080 on this computer. Stop it,
  or start with `-Port` or `-DashboardPort`.
- **Running a command as the backend's user** (plain `docker exec` runs as root and would hide
  permission problems):

  ```bash
  docker exec ocmer-backend docker-entrypoint.sh docker ps
  ```

### Telemetry in OpenSearch (optional)

Saved runs' test case results and attacker events can be copied into OpenSearch and searched there
(Epic 4.6). It's optional: `./run-backend.ps1` doesn't start it, the backend works the same without
it, and nothing is sent to it on its own.

Start and stop it from the repository root. The first start downloads the image, about 1.2 GB:

```powershell
docker compose -f compose.telemetry.yaml up -d    # OpenSearch at http://127.0.0.1:9200, ready in about 20 seconds
docker compose -f compose.telemetry.yaml down     # stop it; add -v to delete its data too
```

It has no sign-in, so it's published on `127.0.0.1` only. Its data is kept in the
`opensearch-telemetry_ocmer-telemetry-data` volume.

The scripts run in the backend container, like the commands above. Inside the container
`127.0.0.1` is the container itself, so `OCMER_OPENSEARCH_URL` tells them where OpenSearch is:

```powershell
# Check that OpenSearch is ready. --send-sample also writes two sample records, finds them and deletes them.
docker exec -e OCMER_OPENSEARCH_URL=http://host.docker.internal:9200 ocmer-backend docker-entrypoint.sh python /repo/backend/scripts/check_opensearch_telemetry.py --send-sample

# Copy saved runs into OpenSearch, read through the API. Running it again doesn't duplicate anything.
docker exec -e OCMER_OPENSEARCH_URL=http://host.docker.internal:9200 ocmer-backend docker-entrypoint.sh python /repo/backend/scripts/forward_run_telemetry.py run-demo-0001 run-demo-0002

# Search by run, by test case, or both. --kind evaluation or attacker narrows it, --json prints whole records.
docker exec -e OCMER_OPENSEARCH_URL=http://host.docker.internal:9200 ocmer-backend docker-entrypoint.sh python /repo/backend/scripts/search_telemetry.py --run-id run-demo-0002
docker exec -e OCMER_OPENSEARCH_URL=http://host.docker.internal:9200 ocmer-backend docker-entrypoint.sh python /repo/backend/scripts/search_telemetry.py --test-case-id tc-02 --kind attacker
```

- Test cases that passed, failed or ended as error are copied as evaluation records, and each
  attacker event as an attacker record. A run's environment events and attack footprint aren't
  copied: they stay in its folder (see [docs/api/dashboard-api.md](docs/api/dashboard-api.md)).
- A run has results and attacker events to copy once its test cases have steps (2.6.3); the
  sample runs have both.
- In Git Bash, start each command with `MSYS_NO_PATHCONV=1`, as for the sample runs.
- Run on this computer instead (from `backend/`, for example
  `uv run python -m scripts.search_telemetry --run-id run-demo-0002`), the scripts need no URL,
  since there `127.0.0.1` is this computer.

### Run locally (without Docker)

Requires [uv](https://docs.astral.sh/uv/), which installs the pinned Python version (3.13) and
dependencies. If Windows blocks `uvicorn.exe` (Smart App Control), use `./run-backend.ps1`
instead.

```bash
cd backend
uv sync                                   # create .venv and install dependencies
uv run fastapi dev src/ocmer/api/app.py   # start the API at http://127.0.0.1:8000
```

The API needs PostgreSQL 14 or later when it starts. It connects to
`postgresql://postgres@localhost:5432/ocmer` unless `OCMER_DATABASE_URL` says otherwise, then
creates the database and runs the migrations. To start it without a database, run
`$env:OCMER_MIGRATE_ON_STARTUP = "false"` first.

As it starts, the API also stops the runs nothing is carrying out any more, such as those it was
carrying out when it last stopped. While it's up, it stops any run still pending or running 30
minutes after it was created. Either way the run ends as error with the reason, and its environment
is removed. Set `OCMER_RUN_TIME_LIMIT_MINUTES` to change the limit. See "Runs that get stuck" in
[docs/api/dashboard-api.md](docs/api/dashboard-api.md).

Open <http://127.0.0.1:8000/docs> for API documentation. The dashboard API
 is described in [docs/api/dashboard-api.md](docs/api/dashboard-api.md).

## Dashboard

The operator dashboard is a Vue 3 app (TypeScript, Vite, Vue Router, Pinia and PrimeVue 4)
in `dashboard/`. It requires Node.js 22.18+ or 24.12+.

```bash
cd dashboard
npm install       # install dependencies
npm run dev       # start the dev server at http://localhost:5173 using mock data
npm run dev:api   # start the dev server using the backend at http://localhost:8000
npm run build     # type-check and build for production into dashboard/dist
npm test          # run the unit tests once (needs Node.js 22.22+ or 24.15+, for jsdom)
```

On GitHub, every pull request that changes `dashboard/` or `data/` runs `npm ci`, `npm test` and
`npm run build` on Node.js 24 ([.github/workflows/dashboard.yml](.github/workflows/dashboard.yml)).
The check fails if any of them does.

`npm run dev` runs in **mock mode**: API requests are answered from the sample responses in
`dashboard/src/mocks/fixtures/`, so no backend is needed, and a "Mock data" tag shows in the
menu bar. `npm run dev:api` sends API requests to the backend instead, so start the backend
first. Production builds always use the real API and leave out the mock data.

`./run-backend.ps1` also serves a production build, in its own container at <http://localhost:8080>
([Run the backend](#run-the-backend-preferred)). It's built by `dashboard/Dockerfile` and served by
nginx (`dashboard/nginx.conf`), which forwards `/api`, `/docs` and `/openapi.json` to the backend,
so the dashboard needs no `VITE_API_BASE_URL`. nginx lets an API request take up to three minutes,
since an AI draft can take two.

PrimeVue stays on version 4, which is MIT-licensed. Version 5 moved to a commercial license.

## Ollama integration

### Set up Ollama

Install Ollama from https://ollama.com/download and make sure it is running.

Download the model:

```powershell
ollama pull llama3.2:3b
ollama list
```

We are using llama3.2:3b for now. We can choose a different model
later. Download the selected model on the computer running Ollama.
Larger models need more memory and may run slower.

### Start the backend

From the project root:

```powershell
cd backend
uv sync --locked
uv run fastapi dev src/ocmer/api/app.py
```

The backend also needs PostgreSQL when it starts. See
[Run locally (without Docker)](#run-locally-without-docker), or use `./run-backend.ps1`.

By default, the backend connects to http://127.0.0.1:11434 and uses
llama3.2:3b. The connection timeout is 10 seconds, and the generation
timeout is 120 seconds.

To change these settings, set them in the same PowerShell terminal
before starting the backend:

```powershell
$env:OCMER_OLLAMA_BASE_URL = "http://127.0.0.1:11434"
$env:OCMER_OLLAMA_MODEL = "llama3.2:3b"
$env:OCMER_OLLAMA_TIMEOUT_SECONDS = "10"
$env:OCMER_OLLAMA_GENERATION_TIMEOUT_SECONDS = "120"
```

Restart the backend after changing settings. These variables apply to
the current terminal session. The backend does not automatically read
`.env`. The settings are also listed in `.env.example`.

These steps run the backend and Ollama locally. If the backend runs
in Docker, it needs an address that reaches Ollama from the container.
Inside a container, 127.0.0.1 points to the container itself.

### Check the connection

Open http://127.0.0.1:8000/api/ollama/status.

If Ollama is running and the selected model is installed, you should see:

```json
{
  "connected": true,
  "model": "llama3.2:3b",
  "model_available": true
}
```

If `model_available` is false, download the configured model or change
the setting to a model that is already installed.

### Send a prompt

Open http://127.0.0.1:8000/docs.

Find POST /api/ollama/generate, click Try it out, and enter:

```json
{
  "prompt": "Say hello in one short sentence."
}
```

Click Execute. You should get a response like this:

```json
{
  "model": "llama3.2:3b",
  "response": "Hello!"
}
```

The answer may vary. Prompts cannot be blank or longer than 16,000
characters. The endpoint returns the full answer at once. The first
request may take longer while Ollama loads the model.

If something goes wrong, the response includes an error message:

- 422: Check the request body and prompt.
- 502: Check the model, service address, and Ollama logs.
- 503: Make sure Ollama is running and the address is correct.
- 504: Try a shorter prompt or increase the generation timeout.

### Run the tests

From the backend folder:

```powershell
uv sync --locked
uv run pytest tests/test_ollama.py -q
```

The tests use simulated Ollama responses, so Ollama does not need to
be running. They check successful requests, invalid prompts, connection
errors, missing models, malformed responses, and timeouts.

The database tests need PostgreSQL. They build their own `ocmer_test` databases on
the server in `OCMER_DATABASE_URL`, never touch the `ocmer` database, and are skipped
when PostgreSQL is not running. To use a throwaway server on port 5433:

```powershell
docker run -d --name ocmer-test-pg -e POSTGRES_HOST_AUTH_METHOD=trust -p 127.0.0.1:5433:5432 postgres:17
$env:OCMER_DATABASE_URL = "postgresql://postgres@127.0.0.1:5433/ocmer"
uv run pytest -q
```

## AI scenario generation (Sprint 2)

With the backend and Ollama running, send a goal to
`POST /api/ollama/scenario`.

The initial template catalog supports Ubuntu 24.04 verification and
`/target-data` directory verification. These baseline templates are
proposed for team review.

The endpoint validates generated candidates against the shared scenario
format, AI schema, and selected template. Unsupported goals return 422;
invalid model output returns 502. Generation does not execute a scenario.

### Export a candidate file with PowerShell

Run from the repository root:

```powershell
$body = @{
    goal = "Verify that the target data directory exists"
} | ConvertTo-Json

$result = Invoke-RestMethod `
    -Uri "http://127.0.0.1:8000/api/ollama/scenario" `
    -Method Post `
    -ContentType "application/json" `
    -Body $body `
    -ErrorAction Stop

if ($null -eq $result.candidate) {
    throw "The response did not contain a candidate."
}

$candidatePath = Join-Path $env:TEMP "ocmer-candidate-scenario.json"
$candidateJson = $result.candidate | ConvertTo-Json -Depth 20
[System.IO.File]::WriteAllText($candidatePath, $candidateJson)
Write-Output "Saved candidate to $candidatePath"
```

Only the candidate is exported; the API response wrapper is excluded.

### Run the relevant tests

```powershell
$env:OCMER_MIGRATE_ON_STARTUP = "false"
uv run --project backend pytest backend/tests/test_ai_scenario_generation.py backend/tests/test_ai_scenario_validation.py backend/tests/test_scenario_validation.py backend/tests/test_ollama.py -q
```

Database startup is disabled for these tests. This does not verify
database integration or completion of the SCRUM-206 dependency.

## Drafts the AI writes itself (3.7)

Draft with AI on the New scenario page can also have the AI write a
scenario's test cases and steps from a goal in your own words ("Written by
the AI"), as well as copy a template. The draft waits for approval: its
review page marks the steps to look at, asks you to tick that you've read
every command before approving, and can try the draft once on a temporary
range first (Try it). The API is described in `docs/api/dashboard-api.md`
("Drafts the AI writes itself" and "Trying a draft").

What the AI may use is `data/ai/authoring-policy.json`: the target's facts
and commands, the profiles, the approved tool images, the limits and the
examples. After the target's Dockerfile changes, or a tool image is added to
the policy (pull it first), check the policy against the real images:

```powershell
cd backend
uv run python scripts/check_authoring_policy.py
```

To measure how well the configured model writes drafts, with Ollama running
(it saves and runs nothing; `--model` must name an installed model):

```powershell
uv run python scripts/evaluate_ai_drafts.py --tries 3 --out ai-drafts.json
```

Its tests: `backend/tests/test_ai_scenario_writing.py`,
`test_scenario_drafts_api.py` and `test_scenario_trial.py`.
# capstone-team3-cyber-mission-emulation-range

## Config Instructions

### How to build the docker image

Start Docker Desktop application

[Docker Link](https://docs.docker.com/desktop/)

$ ./build.ps1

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

Target environments (ranges) can be created programmatically from the Linux
target template, without running Docker commands by hand. Each range gets its
own Compose project (`ocmer-<range_id>`) and its own internal network, so
ranges are isolated from each other and from the manual `scale.ps1` workflow.

From the `backend/` directory (requires [uv](https://docs.astral.sh/uv/)):

```bash
uv run python scripts/create_range.py range-001 --replicas 3
uv run python scripts/create_range.py range-002 --profile lab --replicas 2
```

Containers are created but not started, per the lifecycle contract. Start a
created or stopped environment with:

```bash
uv run python scripts/start_range.py range-001
```

Stop a running environment while preserving its containers for restart with:

```bash
uv run python scripts/stop_range.py range-001
```

Destroy an environment, removing its containers and network (irreversible),
with:

```bash
uv run python scripts/destroy_range.py range-001
```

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

### Run the backend in Docker (preferred)

The backend has its own image, which the application's Docker Compose file will start
alongside the frontend. To build and run it on its own, from the repository root:

```bash
docker build -t ocmer-backend backend
docker run --rm -p 8000:8000 ocmer-backend
```
Open <http://127.0.0.1:8000/docs> for API documentation. 

### Run locally

Requires [uv](https://docs.astral.sh/uv/), which installs the pinned Python version (3.13) and dependencies.

```bash
cd backend
uv sync                                   # create .venv and install dependencies
uv run fastapi dev src/ocmer/api/app.py   # start the API at http://127.0.0.1:8000
```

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
```

`npm run dev` runs in **mock mode**: API requests are answered from the sample responses in
`dashboard/src/mocks/fixtures/`, so no backend is needed, and a "Mock data" tag shows in the
menu bar. `npm run dev:api` sends API requests to the backend instead, so start the backend
first. Production builds always use the real API and leave out the mock data.

PrimeVue stays on version 4, which is MIT-licensed. Version 5 moved to a commercial license.

## Ollama integration

Install Ollama, then download the model:

```powershell
ollama pull llama3.2:3b
```

From the repository root, start the backend:

```powershell
cd backend
uv sync --locked
uv run fastapi dev src/ocmer/api/app.py
```

Open http://127.0.0.1:8000/api/ollama/status to check the connection.
A successful check returns:

```json
{"connected":true,"model":"llama3.2:3b","model_available":true}
```

The default model is currently llama3.2:3b. Connection settings can be
changed with the OCMER_OLLAMA_BASE_URL, OCMER_OLLAMA_MODEL, and
OCMER_OLLAMA_TIMEOUT_SECONDS environment variables. The backend does
not automatically load these settings from a .env file.
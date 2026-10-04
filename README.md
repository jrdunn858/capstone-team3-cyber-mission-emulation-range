# capstone-team3-cyber-mission-emulation-range

## Config Instructions

### how to start Docker Container

- $ ./build.ps1

### How to stop docker container

- $ ./exit.ps1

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
npm run dev       # start the dev server at http://localhost:5173
npm run build     # type-check and build for production into dashboard/dist
```

PrimeVue stays on version 4, which is MIT-licensed. Version 5 moved to a commercial license.

# capstone-team3-cyber-mission-emulation-range

## Config Instructions

### how to start Docker Container

- $ ./build.ps1

### How to stop docker container

- $ ./exit.ps1

## Backend API

Requires [uv](https://docs.astral.sh/uv/), which installs the pinned Python version (3.13) and dependencies.

```bash
cd backend
uv sync                                   # create .venv and install dependencies
uv run fastapi dev src/ocmer/api/app.py   # start the API at http://127.0.0.1:8000
```

Open <http://127.0.0.1:8000/docs> for interactive API documentation. The dashboard API
contract is described in [docs/api/dashboard-api.md](docs/api/dashboard-api.md).

### Run the backend in Docker

The backend has its own image, which the application's Docker Compose file will start
alongside the frontend. To build and run it on its own, from the repository root:

```bash
docker build -t ocmer-backend backend
docker run --rm -p 8000:8000 ocmer-backend
```

The image installs the locked dependencies from `backend/uv.lock` and runs the API as a
non-root user on port 8000.

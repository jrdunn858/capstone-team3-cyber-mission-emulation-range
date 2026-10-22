# OCMER backend API image.
# Build from the repository root:  docker build -t ocmer-backend backend
# Run the API only:                docker run --rm -p 127.0.0.1:8000:8000 ocmer-backend
# Run with access to the host's Docker (for the range lifecycle): see "Run the backend in
# Docker" in the README.

# Docker's command-line tools, copied into the runtime stage below. Keep the version close to
# the team's Docker Desktop; changing this one value updates both the CLI and its Compose plugin.
ARG DOCKER_CLI_VERSION=28.3.3
FROM docker:${DOCKER_CLI_VERSION}-cli AS docker-cli

# --- Build stage: install the locked dependencies and the ocmer package into a virtualenv.
FROM python:3.13-slim AS build

COPY --from=ghcr.io/astral-sh/uv:0.12.21 /uv /bin/uv

# Use the image's Python instead of downloading one, and copy files out of uv's cache
# so the virtualenv still works after the cache mount is gone.
ENV UV_PYTHON_DOWNLOADS=0 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

WORKDIR /app

# Dependencies first, so editing source code doesn't reinstall them on every build. (As recommended in the Docker Workshop class)
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    uv sync --locked --no-dev --no-install-project

COPY . .
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-editable

# --- Runtime stage: Python, the virtualenv and Docker's command-line tools; the server runs as
# the non-root user ocmer.
FROM python:3.13-slim

# The docker CLI and Compose plugin let the range lifecycle (1.2) manage target environments
# through the host's Docker, whose socket is mounted at run time ("Docker outside of Docker").
# No Docker daemon runs in this image.
COPY --from=docker-cli /usr/local/bin/docker /usr/local/bin/docker
COPY --from=docker-cli /usr/local/libexec/docker/cli-plugins/docker-compose \
     /usr/local/libexec/docker/cli-plugins/docker-compose

# ocmer has a home directory because the docker CLI keeps its settings in ~/.docker.
RUN groupadd --system ocmer && useradd --system --gid ocmer --create-home ocmer

COPY --from=build --chown=ocmer:ocmer /app/.venv /app/.venv

# The container starts as root only so this script can give ocmer the mounted Docker socket's
# group; it then runs the server as ocmer (see docker-entrypoint.sh). Windows line endings are
# stripped in case the file was checked out with them.
COPY docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh
RUN sed -i 's/\r$//' /usr/local/bin/docker-entrypoint.sh \
    && chmod 755 /usr/local/bin/docker-entrypoint.sh

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1

EXPOSE 8000

ENTRYPOINT ["docker-entrypoint.sh"]
CMD ["uvicorn", "ocmer.api.app:app", "--host", "0.0.0.0", "--port", "8000"]

# OCMER backend API image.
# Build from the repository root:  docker build -t ocmer-backend backend
# Run:                             docker run --rm -p 8000:8000 ocmer-backend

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

# --- Runtime stage: just Python and the virtualenv, running as a non-root user.
FROM python:3.13-slim

RUN groupadd --system ocmer && useradd --system --gid ocmer --no-create-home ocmer

COPY --from=build --chown=ocmer:ocmer /app/.venv /app/.venv

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1

USER ocmer
EXPOSE 8000

CMD ["uvicorn", "ocmer.api.app:app", "--host", "0.0.0.0", "--port", "8000"]

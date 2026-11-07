# Range Lifecycle → FastAPI Integration

Service: `ocmer.services.range_lifecycle.DockerComposeRangeLifecycle` — implemented and verified; only the HTTP layer is missing. Full behavior reference: [1.2-API-Interfacing.md](1.2-API-Interfacing.md).

## Instantiation

```python
from ocmer.services.range_lifecycle import (
    DockerComposeRangeLifecycle,   # construct with no args; config from OCMER_* env vars
    setup_lifecycle_logging,       # call ONCE in the app lifespan, not per request
    RangeError, InvalidRangeError, DuplicateRangeError, RangeNotFoundError, RangeOperationError,
)
```

All methods block (Docker subprocesses): define handlers as plain `def` (threadpool) or `run_in_threadpool` — never `await`. If Docker is unreachable, operations raise `RangeOperationError`.

## Operations

Protocol (`RangeLifecycle` — frozen, do not extend):

| Method | Returns | Raises |
| --- | --- | --- |
| `create(range_id, profile="baseline", replicas=1)` | `status: "created"`, `profile`, `replicas`, `containers`, `network`, `message` | `InvalidRangeError`, `DuplicateRangeError`, `RangeOperationError` |
| `start(range_id)` | `status: "running"`, `containers` (`{name, status}`), `message` | `RangeNotFoundError`, `RangeOperationError` |
| `stop(range_id)` | `status: "stopped"`, `containers`, `message` | `RangeNotFoundError`, `RangeOperationError` |
| `destroy(range_id)` | `status: "destroyed"`, `removed_containers`, `removed_network`, `message` | `RangeNotFoundError`, `RangeOperationError` |

Implementation extensions (same class, not on the Protocol):

| Method | Returns | Raises |
| --- | --- | --- |
| `status(range_id)` | `status` (`running`/`created`/`stopped`/`partial`/`missing`), `active`, `profile`, `replicas`, `created_at`/`last_started_at`/`last_stopped_at`, `containers`, `network` (`{name, exists}`), `message` | `InvalidRangeError`, `RangeNotFoundError` |
| `list()` | `ranges` (`{range_id, status, active, containers, profile}`), `active_ranges`, `message` | — |
| `reset(range_id, start=False)` | `status` `"created"`/`"running"`, `profile`, `replicas`, `containers`, `network`, `stopped_containers`, `removed_containers`, `removed_network`, `started_containers`, `message` | `RangeNotFoundError`, `InvalidRangeError`, `RangeOperationError` |
| `verify_teardown(range_id)` | `status` `"clean"`/`"leftovers_found"`, `leftover_containers` (`{name, status}`), `leftover_network`, `message` | `InvalidRangeError`, `RangeOperationError` |
| `check_network_health(range_id)` | `status` `"passed"`/`"failed"`/`"skipped"`, `pairs_tested`, `failed_pairs` (`{source, destination}`), `message` | `InvalidRangeError`, `RangeOperationError` |
| `kill(range_id)` | `status` `"killed"`, `removed_containers` (names), `removed_network`, `leftovers` (`{status`, `leftover_containers` (names)`, `leftover_network}`), `message` — instant, best-effort; never raises `RangeNotFoundError` | `InvalidRangeError`, `RangeOperationError` |

`kill` is the kill switch's environment half (story 1.5): used by
`POST /api/runs/{run_id}/kill` through `ocmer.services.kill_switch.tear_down_run`,
not by the range routes. Residue a kill leaves behind is routed through the
normal teardown there (1.5.4): `clean_up_leftovers` runs `destroy` on it
automatically; only what `destroy` can't remove reaches the run record as a
failed cleanup.

All return plain `dict` — shape with Pydantic response models. `start`/`stop` on an already-started/stopped range succeed with an "already ..." message (idempotent), not errors.

## Exceptions → HTTP

| Exception | Meaning | Status |
| --- | --- | --- |
| `InvalidRangeError` | bad `range_id`, unknown `profile`, `replicas < 1` | 422 |
| `DuplicateRangeError` | range already exists | 409 |
| `RangeNotFoundError` | no such range | 404 |
| `RangeOperationError` | Docker operation failed | 503 |

Catch `RangeError` (base class) as the fallback so no lifecycle error becomes a 500.

## Request validation

- `range_id`: `^[a-z0-9][a-z0-9_-]*$`
- `profile`: `baseline` | `default` | `lab`
- `replicas`: integer ≥ 1
- Run environments: `range_id` **is** the run key (`run-YYYYMMDD-HHMMSS-<microseconds>`, `ocmer.services.run_keys.new_run_key()`) — all methods work on them unchanged.

## Routes (proposed)

| Route | Calls |
| --- | --- |
| `GET /api/ranges` | `list()` |
| `POST /api/ranges` | `create(...)` |
| `GET /api/ranges/{range_id}` | `status(range_id)` |
| `POST /api/ranges/{range_id}/start` | `start(range_id)` |
| `POST /api/ranges/{range_id}/stop` | `stop(range_id)` |
| `DELETE /api/ranges/{range_id}` | `destroy(range_id)` |
| `POST /api/ranges/{range_id}/reset` | `reset(range_id, start)` |

Wiring: `routes/ranges.py` with `APIRouter(prefix="/api/ranges", tags=["ranges"])`, schemas under `schemas/`, `app.include_router(ranges.router)` in `app.py`, and add the router to `openapi_export.py`. `verify_teardown` belongs to the run-cleanup flow (`RunDetail.cleanup_status`), not a core range route.

## Rules

1. Handlers must call the service — a JSON status alone manages nothing.
2. Do not add operations to the Protocol; extensions go on `DockerComposeRangeLifecycle`.
3. Do not shell out to `backend/scripts/` (demo CLIs).
4. Never read/write `data/ranges.json` or `data/lifecycle.log` from route code — use `status()`/`list()`.
5. Rollback/failure handling is the service's job; routes only translate results and errors.

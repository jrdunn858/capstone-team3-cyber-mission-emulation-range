# Epic 4.7 — Environment observations

4.7.1 defines **what to capture** (the contract below). The 4.7.2 collector captures it from each run's real targets, and 4.7.3 stores it per run and serves it at `GET /api/runs/{run_id}/environment-events`. [How it's collected](#how-its-collected-472-and-473) says when and how. For where it sits in the run pipeline, see the run pipeline section of [docs/api/dashboard-api.md](api/dashboard-api.md). Environment events aren't sent to OpenSearch.

## Critical distinction: requested vs. observed

`RunDetail.environment_config` is the **requested scenario snapshot**, not a measurement of the target. In the current application, only the selected Docker profile and replica count are applied. Other example settings, including `os_version`, `ssh_password_auth`, and `fail2ban`, may be present in the snapshot without changing the container. **Never use those requested values as environment observations.**

Observations must be collected directly from the running target or from an inspection service. E.g. reading `/etc/os-release` *inside the target* provides `observed_os_id` and `observed_os_version_id`, and the 4.7.2 collector does exactly that. An unreadable target results in a missing observation, not a fabricated identity.

## Event types and measurement conditions

All events carry a required validated `run_id`, timezone-aware UTC `timestamp`, optional `test_case_id` and `target_id`, and a declared observation source. Unknown fields are rejected.

| Event type | Source | Required observed values | Optional measurements and conditions |
| --- | --- | --- | --- |
| `target_identity` | `target_probe` | `observed_os_id` | `observed_os_version_id` if present in the target's `/etc/os-release` |
| `target_response` | `target_probe` | Probe name and outcome (`responded`, `connection_refused`, `timed_out`, `unreachable`) | `response_time_ms` required only for `responded`; `http_status_code` allowed only when an actual response was received. Missing response means `null` response time, **not** zero. |
| `recovery_check` | `target_probe`, `janitor_report` | Resource ID, recovery state (`true`, `false`, `null`) | For confirmed recovery, both `failure_observed_at` and `recovered_at` must exist; duration is derived from their difference. An unknown or failed recovery has `null` duration. |
| `resource_observation` | `target_probe`, `docker_inspect`, `docker_stats`, `janitor_report` | Resource type, ID, and actually observed state | `change_detected` derives from a separately observed baseline and current state; without baseline it is `null`. CPU and memory values are only accepted with `docker_stats` source. |

A model can verify that evidence fields were supplied and are internally consistent; it **cannot independently prove** that the supplied probe genuinely ran. The 4.7.2 collector must preserve the evidence provenance and avoid reading desired configuration as if it were observed state.

## How it's collected (4.7.2 and 4.7.3)

**When.** `RunEnvironmentCollector` (`backend/src/ocmer/services/environment_collection.py`) takes two looks at a run's environment, both from the run pipeline (`run_pipeline.py`):
- the first right after the environment is up, before the run starts;
- the last after the run finishes, before the teardown.

Neither is counted in the run's time. After a kill or a failure, the last look is still made before the teardown, and it finds nothing once a kill has removed the targets.

**What each look records.** For each of the run's containers (`ocmer-<run_id>-linux-target-<n>`, taken from the lifecycle's `status` for that run only):
- a `resource_observation` of its state. The first look's state is the baseline, so a target that stopped during the run shows `change_detected: true`.
- for a running target:
  - the first time, a `target_identity` from `/etc/os-release`;
  - a `target_response` for `docker exec /bin/true`. Its `response_time_ms` is the `docker exec` round trip, mostly Docker's own overhead, not a service's response time.
- a `recovery_check` when a probe that failed later answers.

**Within a test case.** After each test case that ran, the step runner (`ocmer.services.step_execution`, 2.6.3) calls `capture(test_case_id=...)` with the test case's ID, so its observations carry the test case and its probe can be paired with the test case's commands. No TCP probes are made, since a scenario names no ports; `capture(..., tcp_ports=...)` connects from inside the target when one does. A test case with no steps gets no look, and a look that fails is logged and skipped.

**Limits.**
- Every probe runs under GNU `timeout 2` inside the target, so a stuck command doesn't stay behind. Exit 124 is recorded as `timed_out`.
- The host stops waiting after 3 seconds, a backstop for Docker itself not answering.
- At most 4 KB of `/etc/os-release` is read, and bytes that aren't text are replaced.
- A look that fails, or an event that can't be saved, is left out. It never stops or changes the run.

**Where and how it's read.**
- Events go to `data/runs/<run_id>/environment_events.jsonl`, never into the attacker log `events.jsonl`. Lines are added as they're observed, and a line left unfinished doesn't hide the next one.
- `GET /api/runs/{run_id}/environment-events` checks the run exists first, and returns only complete, valid lines naming that run.
- Run IDs follow the same rule as the attacker event log (the range ID rule, migration 0004), so every run the database has can be read.

**In the attack footprint (4.8).** Only an observation that could show an effect is paired with an attacker action: a probe that got no answer, a test case's own probe, a confirmed or failed recovery, or a changed state. The routine look's probe that simply answered, with no test case, stays context and is never paired.

## Verification

From `backend`:

```powershell
uv run pytest -q tests/test_environment_events.py tests/test_environment_collection.py tests/test_environment_event_persistence.py
```

`test_environment_events.py` needs no Docker or PostgreSQL. It covers valid event types, missing run IDs, contradictory measured values, recovery derivation, unknown baseline states and multi-run separation. The collector and persistence tests use a fake Docker; two persistence tests need PostgreSQL, as the run pipeline tests in `test_run_pipeline.py` do.

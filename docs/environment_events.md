# Epic 4.7.1 — Environment observation contract

This story defines **what to capture**. It does **not** itself inspect Docker, persist a new log, or add OpenSearch ingestion. Those are follow-up tasks in 4.7.2 and related integration work.

## Critical distinction: requested vs. observed

`RunDetail.environment_config` is the **requested scenario snapshot**, not a measurement of the target. In the current application, only the selected Docker profile and replica count are applied. Other example settings, including `os_version`, `ssh_password_auth`, and `fail2ban`, may be present in the snapshot without changing the container. **Never use those requested values as environment observations.**

Observations must be collected directly from the running target or from an inspection service. E.g. `cat /etc/os-release` *inside the target* provides `observed_os_id` and `observed_os_version_id`. A future 4.7.2 collector can execute that probe. An unreadable target should result in a missing/failed observation, not a fabricated identity.

## Event types and measurement conditions

All events carry a required validated `run_id`, timezone-aware UTC `timestamp`, optional `test_case_id` and `target_id`, and a declared observation source. Unknown fields are rejected.

| Event type | Source | Required observed values | Optional measurements and conditions |
| --- | --- | --- | --- |
| `target_identity` | `target_probe` | `observed_os_id` | `observed_os_version_id` if present in the target's `/etc/os-release` |
| `target_response` | `target_probe` | Probe name and outcome (`responded`, `connection_refused`, `timed_out`, `unreachable`) | `response_time_ms` required only for `responded`; `http_status_code` allowed only when an actual response was received. Missing response means `null` response time, **not** zero. |
| `recovery_check` | `target_probe`, `janitor_report` | Resource ID, recovery state (`true`, `false`, `null`) | For confirmed recovery, both `failure_observed_at` and `recovered_at` must exist; duration is derived from their difference. An unknown or failed recovery has `null` duration. |
| `resource_observation` | `target_probe`, `docker_inspect`, `docker_stats`, `janitor_report` | Resource type, ID, and actually observed state | `change_detected` derives from a separately observed baseline and current state; without baseline it is `null`. CPU and memory values are only accepted with `docker_stats` source. |

A model can verify that evidence fields were supplied and are internally consistent; it **cannot independently prove** that the supplied probe genuinely ran. The 4.7.2 collector must preserve the evidence provenance and avoid reading desired configuration as if it were observed state.

## Suggested collection integration (future 4.7.2)

- Use the run ID / Docker range ID already established by `run_pipeline.py`.
- Read `/etc/os-release` from an actual target container rather than `Scenario.environment_config`.
- For network response events, record the probed endpoint and measured time only after a real response.
- For recovery, compare a confirmed failure observation with a later confirmed recovery check; do not infer recovery from a cleanup request alone.
- For resource changes, compare an observed baseline snapshot against a later direct inspection or Janitor report.
- Keep unsuccessful or missing measurements as `null`; do not convert unknown to `0`, `false`, or an expected scenario value.
- Persist a separate run-specific `environment_events.jsonl` stream or other agreed sink in 4.7.2, with read-only sharing into 4.8 correlation. **Do not write these event types into** the existing `events.jsonl` attacker log, which validates only attacker actions.

## Verification

From `backend`:

```powershell
uv run pytest -q tests/test_environment_events.py
```

The tests require no Docker or PostgreSQL and cover valid event types, missing run IDs, contradictory measured values, recovery derivation, unknown baseline states, and multi-run separation.

-- Migration 0004: run IDs follow the range ID rule.
-- Each run's environment is the range whose range_id is the run's run_key
-- (docs/api/dashboard-api.md), and range IDs allow only lowercase letters, digits,
-- '-' and '_', starting with a letter or digit (_RANGE_ID_PATTERN in
-- services/range_lifecycle.py). 0001 also allowed uppercase letters and '.', which
-- a range can't use, so the check is replaced under the same name.

ALTER TABLE ocmer.scenario_executions
    DROP CONSTRAINT IF EXISTS scenario_executions_run_key_format;

ALTER TABLE ocmer.scenario_executions
    ADD CONSTRAINT scenario_executions_run_key_format
        CHECK (run_key ~ '^[a-z0-9][a-z0-9_-]*$');

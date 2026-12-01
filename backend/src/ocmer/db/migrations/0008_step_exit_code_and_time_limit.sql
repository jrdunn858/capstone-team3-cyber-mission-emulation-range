-- Migration 0008: every CLI_COMMAND step has an exit code, and each step can have a time limit (2.6.1).
-- 0007 let a step check its exit code, its output, or both. A step now always checks its exit code
-- (expected_status_code), and the output check (expected_output) is extra. 0007 is left as it was,
-- since a database that already ran it wouldn't run an edited copy.
--
-- 0007's checks applied to every kind of step. They now apply to CLI_COMMAND steps only, so an
-- HTTP_POST step can still expect a status code such as 404. timeout_seconds matches
-- data/scenario.schema.json: 1 to 600, or empty for the default (30 seconds).

ALTER TABLE ocmer.test_steps
    ADD COLUMN timeout_seconds integer;

ALTER TABLE ocmer.test_steps
    DROP CONSTRAINT test_steps_status_code_range,
    DROP CONSTRAINT test_steps_pass_check_present,
    ADD CONSTRAINT test_steps_cli_command_present
        CHECK (action_type <> 'CLI_COMMAND' OR payload_template IS NOT NULL),
    ADD CONSTRAINT test_steps_cli_exit_code_valid
        CHECK (action_type <> 'CLI_COMMAND'
               OR (expected_status_code IS NOT NULL AND expected_status_code BETWEEN 0 AND 255)),
    ADD CONSTRAINT test_steps_timeout_range
        CHECK (timeout_seconds IS NULL OR timeout_seconds BETWEEN 1 AND 600);

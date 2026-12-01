-- Migration 0007: test case steps and pass checks in ocmer.test_steps (2.6.1).
-- A CLI_COMMAND step runs inside the target container (docker exec), so it has no HTTP
-- target_endpoint. Its command is saved in payload_template, its exit-code pass check in
-- expected_status_code (0 to 255), and its output-contains pass check in expected_output.
-- Each string column's length matches maxLength in data/scenario.schema.json.

ALTER TABLE ocmer.test_steps
    ALTER COLUMN target_endpoint DROP NOT NULL,
    ALTER COLUMN payload_template TYPE varchar(1000),
    ADD COLUMN expected_output varchar(1000);

ALTER TABLE ocmer.test_steps
    DROP CONSTRAINT test_steps_endpoint_nonempty,
    ADD CONSTRAINT test_steps_endpoint_nonempty
        CHECK (target_endpoint IS NULL OR btrim(target_endpoint) <> ''),
    ADD CONSTRAINT test_steps_payload_nonempty
        CHECK (payload_template IS NULL OR btrim(payload_template) <> ''),
    ADD CONSTRAINT test_steps_expected_output_nonempty
        CHECK (expected_output IS NULL OR btrim(expected_output) <> ''),
    ADD CONSTRAINT test_steps_status_code_range
        CHECK (expected_status_code IS NULL OR expected_status_code BETWEEN 0 AND 255),
    ADD CONSTRAINT test_steps_pass_check_present
        CHECK (expected_status_code IS NOT NULL OR expected_output IS NOT NULL);

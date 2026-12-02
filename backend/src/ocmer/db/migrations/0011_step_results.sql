-- Migration 0011: how each of a test case's steps turned out, on the run's results (2.6.4).
-- A test case's result already keeps what was observed as one text, actual_outcome. step_results
-- keeps each of its steps as data, in order: its number, command, where it ran, its result, exit code
-- and time, and the end of its outputs. Runs of one scenario on different settings can then be
-- compared step by step (5.8.1), to show which command passed or failed in each.
-- Null until the test case has been executed, and for test cases executed before this migration;
-- an empty list for a test case with no steps.

ALTER TABLE ocmer.execution_test_results
    ADD COLUMN step_results jsonb,
    ADD CONSTRAINT execution_test_results_step_results_list
        CHECK (step_results IS NULL OR jsonb_typeof(step_results) = 'array');

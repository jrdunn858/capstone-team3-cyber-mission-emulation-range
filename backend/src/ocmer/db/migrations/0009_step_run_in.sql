-- Migration 0009: where each step runs (2.6.2).
-- A step runs in a target ('target', or empty, which means the same) or in the scenario's tool
-- container ('tool'). The tool container's image is a scenario setting (environment_config.tool_image),
-- so it's saved with the other settings in environment_configurations.settings and needs no column.
-- Like data/scenario.schema.json, this can't check that a 'tool' step's scenario has a tool image;
-- the backend's scenario check does (ocmer.api.schemas.scenarios.Scenario).

ALTER TABLE ocmer.test_steps
    ADD COLUMN run_in text,
    ADD CONSTRAINT test_steps_run_in_valid
        CHECK (run_in IS NULL OR run_in IN ('target', 'tool'));

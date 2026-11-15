-- Migration 0006: why a run ended as error (5.14.1).
-- A run ends as error when it couldn't be carried out, for example because its
-- environment couldn't be created or started. The run record only said that it
-- happened: the cause went to the command line and the lifecycle log, where the
-- dashboard can't show it. error_reason keeps it on the run.
--
-- Only an error run has a reason, and it's optional: a run that ended as error
-- before this migration, or was finished without a reason, has none.

ALTER TABLE ocmer.scenario_executions
    ADD COLUMN error_reason text,
    ADD CONSTRAINT scenario_executions_error_reason_only_on_error
        CHECK (error_reason IS NULL OR status = 'error'),
    ADD CONSTRAINT scenario_executions_error_reason_nonempty
        CHECK (error_reason IS NULL OR btrim(error_reason) <> '');

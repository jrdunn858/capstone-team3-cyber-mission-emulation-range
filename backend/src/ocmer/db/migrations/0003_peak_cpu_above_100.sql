-- Migration 0003: a run's peak CPU can go above 100.
-- Docker reports CPU as percent of one core, and a run's peak adds up all of its
-- containers (peak_cpu_percent in docs/api/dashboard-api.md), so 150 means one and a
-- half cores were busy. 0001 capped it at 100 and its numeric(6, 3) at 999.999, about
-- 10 busy cores. The column is widened and only the "not below zero" rule is kept.

ALTER TABLE ocmer.scenario_executions
    DROP CONSTRAINT IF EXISTS scenario_executions_cpu_range;

ALTER TABLE ocmer.scenario_executions
    ALTER COLUMN peak_cpu_percent TYPE numeric(9, 3);

ALTER TABLE ocmer.scenario_executions
    ADD CONSTRAINT scenario_executions_cpu_nonnegative
        CHECK (peak_cpu_percent IS NULL OR peak_cpu_percent >= 0);

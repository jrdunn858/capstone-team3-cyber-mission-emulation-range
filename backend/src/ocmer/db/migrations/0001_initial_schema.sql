-- Migration 0001: the initial OCMER schema (PostgreSQL 14+).
-- Follows the Shared Scenario Schema spec. A few extra columns and one extra
-- table are needed by the scenario file (2.1.1/2.1.2) and the dashboard API;
-- those are marked "Added for OCMER" so it's easy to see what isn't in the spec.
-- Don't edit this file once it's merged; add a new numbered migration instead.
-- IF NOT EXISTS is kept so databases made with the old schema.sql still upgrade.

CREATE SCHEMA IF NOT EXISTS ocmer;

-- =========================================================================
-- Module 1: target templates and components
-- =========================================================================

-- One row per target blueprint, e.g. "Linux basic".
CREATE TABLE IF NOT EXISTS ocmer.target_templates (
    template_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    -- Added for OCMER: the short ID scenario files use in "target_template".
    template_key varchar(100) NOT NULL UNIQUE,
    name varchar(100) NOT NULL UNIQUE,
    description text,
    architecture_type varchar(50) NOT NULL,
    target_os_family varchar(50) NOT NULL,
    is_active boolean NOT NULL DEFAULT TRUE,
    created_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT target_templates_key_format CHECK (template_key ~ '^[A-Za-z0-9][A-Za-z0-9._-]*$'),
    CONSTRAINT target_templates_name_nonempty CHECK (btrim(name) <> ''),
    CONSTRAINT target_templates_architecture_valid
        CHECK (architecture_type IN ('MicroVM', 'Docker_Sandbox', 'Hybrid')),
    CONSTRAINT target_templates_os_valid
        CHECK (target_os_family IN ('Linux', 'Windows', 'Container'))
);

CREATE INDEX IF NOT EXISTS idx_target_templates_active
    ON ocmer.target_templates (is_active, architecture_type);

-- Reusable building blocks, like a container image for a web server.
CREATE TABLE IF NOT EXISTS ocmer.target_components (
    component_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    component_name varchar(100) NOT NULL,
    component_type varchar(50) NOT NULL,
    image_uri varchar(255) NOT NULL,
    default_cpu_cores numeric(3, 1) NOT NULL DEFAULT 1.0,
    default_memory_mb integer NOT NULL DEFAULT 1024,
    created_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT target_components_name_nonempty CHECK (btrim(component_name) <> ''),
    CONSTRAINT target_components_type_valid
        CHECK (component_type IN ('Web_Server', 'Database', 'Identity_Provider', 'Gateway')),
    CONSTRAINT target_components_image_nonempty CHECK (btrim(image_uri) <> ''),
    CONSTRAINT target_components_cpu_positive CHECK (default_cpu_cores > 0),
    CONSTRAINT target_components_memory_positive CHECK (default_memory_mb > 0)
);

CREATE INDEX IF NOT EXISTS idx_target_components_type
    ON ocmer.target_components (component_type);

-- Which components make up a template, and how each one is wired in.
CREATE TABLE IF NOT EXISTS ocmer.template_component_mappings (
    mapping_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    template_id uuid NOT NULL REFERENCES ocmer.target_templates(template_id) ON DELETE CASCADE,
    -- RESTRICT: a component can't be deleted while a template still uses it.
    component_id uuid NOT NULL REFERENCES ocmer.target_components(component_id) ON DELETE RESTRICT,
    instance_label varchar(50) NOT NULL,
    -- Stored as text like the spec says (IPv4 or IPv6).
    internal_ip_address varchar(45) NOT NULL,
    launch_order integer NOT NULL DEFAULT 1,
    CONSTRAINT template_component_mappings_label_unique UNIQUE (template_id, instance_label),
    CONSTRAINT template_component_mappings_ip_unique UNIQUE (template_id, internal_ip_address),
    CONSTRAINT template_component_mappings_launch_order_positive CHECK (launch_order > 0)
);

-- =========================================================================
-- Module 2: environment configurations
-- =========================================================================

-- A named set of settings applied to a template. AI-suggested variants
-- start out Pending until a person approves them.
CREATE TABLE IF NOT EXISTS ocmer.environment_configurations (
    config_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    template_id uuid NOT NULL REFERENCES ocmer.target_templates(template_id) ON DELETE CASCADE,
    config_name varchar(100) NOT NULL,
    is_ai_generated boolean NOT NULL DEFAULT FALSE,
    guardrail_approval_status varchar(30) NOT NULL DEFAULT 'Approved',
    background_traffic_level varchar(20) NOT NULL DEFAULT 'Low',
    -- Added for OCMER: the scenario file's "environment_config" map. It isn't tied
    -- to one component, so it doesn't fit config_env_variables.
    settings jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT environment_configurations_name_nonempty CHECK (btrim(config_name) <> ''),
    CONSTRAINT environment_configurations_approval_valid
        CHECK (guardrail_approval_status IN ('Pending', 'Approved', 'Rejected')),
    CONSTRAINT environment_configurations_traffic_valid
        CHECK (background_traffic_level IN ('None', 'Low', 'Medium', 'High')),
    CONSTRAINT environment_configurations_settings_object CHECK (jsonb_typeof(settings) = 'object')
);

CREATE INDEX IF NOT EXISTS idx_env_config_template
    ON ocmer.environment_configurations (template_id, guardrail_approval_status);

-- Environment variables passed to one component under a configuration.
CREATE TABLE IF NOT EXISTS ocmer.config_env_variables (
    env_var_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    config_id uuid NOT NULL REFERENCES ocmer.environment_configurations(config_id) ON DELETE CASCADE,
    component_id uuid NOT NULL REFERENCES ocmer.target_components(component_id) ON DELETE CASCADE,
    var_key varchar(100) NOT NULL,
    var_value text NOT NULL,
    is_secret boolean NOT NULL DEFAULT FALSE,
    CONSTRAINT config_env_variables_key_unique UNIQUE (config_id, component_id, var_key),
    CONSTRAINT config_env_variables_key_nonempty CHECK (btrim(var_key) <> '')
);

-- Firewall rules between components. A NULL component means "any".
CREATE TABLE IF NOT EXISTS ocmer.config_network_rules (
    rule_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    config_id uuid NOT NULL REFERENCES ocmer.environment_configurations(config_id) ON DELETE CASCADE,
    src_component_id uuid REFERENCES ocmer.target_components(component_id) ON DELETE SET NULL,
    dst_component_id uuid REFERENCES ocmer.target_components(component_id) ON DELETE SET NULL,
    port integer NOT NULL,
    protocol varchar(10) NOT NULL DEFAULT 'TCP',
    action varchar(10) NOT NULL DEFAULT 'ALLOW',
    CONSTRAINT config_network_rules_port_range CHECK (port BETWEEN 1 AND 65535),
    CONSTRAINT config_network_rules_protocol_valid CHECK (protocol IN ('TCP', 'UDP', 'ICMP')),
    CONSTRAINT config_network_rules_action_valid CHECK (action IN ('ALLOW', 'DENY'))
);

-- =========================================================================
-- Module 3: vulnerability catalog
-- =========================================================================

-- One row per vulnerability the range can target.
CREATE TABLE IF NOT EXISTS ocmer.vulnerabilities (
    vulnerability_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    -- UNIQUE already creates an index on vuln_code, so the spec's
    -- idx_vuln_code would just be a copy of it.
    vuln_code varchar(50) NOT NULL UNIQUE,
    title varchar(150) NOT NULL,
    severity varchar(20) NOT NULL,
    vulnerability_type varchar(50) NOT NULL,
    mitre_attack_id varchar(20),
    description text,
    CONSTRAINT vulnerabilities_code_nonempty CHECK (btrim(vuln_code) <> ''),
    CONSTRAINT vulnerabilities_title_nonempty CHECK (btrim(title) <> ''),
    CONSTRAINT vulnerabilities_severity_valid CHECK (severity IN ('Low', 'Medium', 'High', 'Critical'))
);

CREATE INDEX IF NOT EXISTS idx_vuln_mitre ON ocmer.vulnerabilities (mitre_attack_id);

-- Official CVE IDs that match a catalog entry.
CREATE TABLE IF NOT EXISTS ocmer.cve_mappings (
    cve_mapping_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    vulnerability_id uuid NOT NULL REFERENCES ocmer.vulnerabilities(vulnerability_id) ON DELETE CASCADE,
    cve_id varchar(20) NOT NULL,
    cvss_score numeric(3, 1),
    CONSTRAINT cve_mappings_unique UNIQUE (vulnerability_id, cve_id),
    CONSTRAINT cve_mappings_cvss_range CHECK (cvss_score BETWEEN 0.0 AND 10.0)
);

-- Which vulnerability is planted in which component of a template.
CREATE TABLE IF NOT EXISTS ocmer.target_vulnerability_bindings (
    binding_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    template_id uuid NOT NULL REFERENCES ocmer.target_templates(template_id) ON DELETE CASCADE,
    vulnerability_id uuid NOT NULL REFERENCES ocmer.vulnerabilities(vulnerability_id) ON DELETE CASCADE,
    target_component_id uuid NOT NULL REFERENCES ocmer.target_components(component_id) ON DELETE CASCADE,
    injection_path varchar(255),
    CONSTRAINT target_vulnerability_bindings_unique UNIQUE (template_id, vulnerability_id, target_component_id)
);

-- =========================================================================
-- Module 4: test cases and test plans
-- =========================================================================

-- One bounded test. Test cases are reusable; a test plan picks which ones to run.
CREATE TABLE IF NOT EXISTS ocmer.test_cases (
    test_case_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    vulnerability_id uuid REFERENCES ocmer.vulnerabilities(vulnerability_id) ON DELETE SET NULL,
    name varchar(150) NOT NULL,
    -- What the test does. A scenario file's "action" is saved here.
    objective text NOT NULL,
    expected_outcome varchar(50) NOT NULL DEFAULT 'Exploit_Success',
    -- Added for OCMER: the scenario file's free-text "expected_outcome",
    -- e.g. "Port 22 accepts connections". The column above only has two options.
    expected_outcome_detail text,
    timeout_seconds integer NOT NULL DEFAULT 60,
    created_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT test_cases_name_nonempty CHECK (btrim(name) <> ''),
    CONSTRAINT test_cases_objective_nonempty CHECK (btrim(objective) <> ''),
    CONSTRAINT test_cases_expected_valid
        CHECK (expected_outcome IN ('Exploit_Success', 'Execution_Blocked')),
    CONSTRAINT test_cases_detail_nonempty
        CHECK (expected_outcome_detail IS NULL OR btrim(expected_outcome_detail) <> ''),
    CONSTRAINT test_cases_timeout_positive CHECK (timeout_seconds > 0)
);

-- The steps inside a test case, in order.
CREATE TABLE IF NOT EXISTS ocmer.test_steps (
    step_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    test_case_id uuid NOT NULL REFERENCES ocmer.test_cases(test_case_id) ON DELETE CASCADE,
    step_number integer NOT NULL,
    action_type varchar(50) NOT NULL,
    target_endpoint varchar(255) NOT NULL,
    payload_template text,
    expected_status_code integer,
    CONSTRAINT test_steps_number_unique UNIQUE (test_case_id, step_number),
    CONSTRAINT test_steps_number_positive CHECK (step_number > 0),
    CONSTRAINT test_steps_action_valid
        CHECK (action_type IN ('HTTP_POST', 'CLI_COMMAND', 'PAYLOAD_DELIVERY')),
    CONSTRAINT test_steps_endpoint_nonempty CHECK (btrim(target_endpoint) <> '')
);

-- A test plan is a configuration plus an ordered list of test cases.
-- Each scenario file (data/scenario.schema.json) is saved as one test plan.
CREATE TABLE IF NOT EXISTS ocmer.test_plans (
    plan_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    -- Added for OCMER: the scenario file's "scenario_id", e.g. "scn-ssh-password-auth-check".
    scenario_key varchar(100) NOT NULL UNIQUE,
    config_id uuid NOT NULL REFERENCES ocmer.environment_configurations(config_id) ON DELETE CASCADE,
    -- The scenario file's "scenario_name" is saved here.
    title varchar(150) NOT NULL,
    -- Added for OCMER: the rest of the scenario file's top-level fields.
    description text,
    scenario_format_version varchar(10) NOT NULL DEFAULT '1.0',
    -- Linked only when the scenario's vulnerability.id matches a catalog vuln_code.
    -- The id, name and version from the file are always kept as written, since a
    -- catalog entry needs more detail (severity, type) than a scenario file has.
    vulnerability_id uuid REFERENCES ocmer.vulnerabilities(vulnerability_id) ON DELETE SET NULL,
    vulnerability_code varchar(50),
    vulnerability_name varchar(150),
    vulnerability_version varchar(50),
    generated_by_ai boolean NOT NULL DEFAULT FALSE,
    human_approved boolean NOT NULL DEFAULT TRUE,
    guardrail_policy_verdict varchar(30) NOT NULL DEFAULT 'Passed',
    created_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT test_plans_scenario_key_format CHECK (scenario_key ~ '^[A-Za-z0-9][A-Za-z0-9._-]*$'),
    CONSTRAINT test_plans_title_nonempty CHECK (btrim(title) <> ''),
    CONSTRAINT test_plans_format_version_supported CHECK (scenario_format_version = '1.0'),
    CONSTRAINT test_plans_vulnerability_name_nonempty
        CHECK (vulnerability_name IS NULL OR btrim(vulnerability_name) <> ''),
    CONSTRAINT test_plans_vulnerability_version_nonempty
        CHECK (vulnerability_version IS NULL OR btrim(vulnerability_version) <> ''),
    CONSTRAINT test_plans_verdict_valid
        CHECK (guardrail_policy_verdict IN ('Passed', 'Flagged', 'Rejected'))
);

CREATE INDEX IF NOT EXISTS idx_test_plans_config ON ocmer.test_plans (config_id);

-- Guardrail from the spec: an AI-generated configuration has to be Approved
-- before a test plan can use it.
CREATE OR REPLACE FUNCTION ocmer.check_plan_config_approved() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM ocmer.environment_configurations
        WHERE config_id = NEW.config_id
          AND is_ai_generated
          AND guardrail_approval_status <> 'Approved'
    ) THEN
        RAISE EXCEPTION 'Configuration % is AI-generated and has not been approved', NEW.config_id
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$;

CREATE OR REPLACE TRIGGER test_plans_config_approved
    BEFORE INSERT OR UPDATE OF config_id ON ocmer.test_plans
    FOR EACH ROW EXECUTE FUNCTION ocmer.check_plan_config_approved();

-- Which test cases a plan runs, and in what order.
CREATE TABLE IF NOT EXISTS ocmer.test_plan_cases (
    plan_case_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    plan_id uuid NOT NULL REFERENCES ocmer.test_plans(plan_id) ON DELETE CASCADE,
    test_case_id uuid NOT NULL REFERENCES ocmer.test_cases(test_case_id) ON DELETE CASCADE,
    -- Added for OCMER: the stable ID from the scenario file, e.g. "tc-01" (2.1.2).
    -- Run results and attacker events refer to a test case by this ID.
    test_case_key varchar(100) NOT NULL,
    execution_order integer NOT NULL,
    CONSTRAINT test_plan_cases_order_unique UNIQUE (plan_id, execution_order),
    CONSTRAINT test_plan_cases_case_unique UNIQUE (plan_id, test_case_id),
    -- Two test cases in one plan can't share an ID, but two plans can both have "tc-01".
    CONSTRAINT test_plan_cases_key_unique UNIQUE (plan_id, test_case_key),
    CONSTRAINT test_plan_cases_key_format CHECK (test_case_key ~ '^[A-Za-z0-9][A-Za-z0-9._-]*$'),
    CONSTRAINT test_plan_cases_order_positive CHECK (execution_order > 0)
);

-- =========================================================================
-- Module 5: executions, results and metrics
-- =========================================================================

-- One run of a test plan. The dashboard calls this a "run".
CREATE TABLE IF NOT EXISTS ocmer.scenario_executions (
    execution_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    -- Added for OCMER: the readable run ID the dashboard API uses, e.g. "run-0001".
    run_key varchar(100) NOT NULL UNIQUE,
    -- RESTRICT: a plan can't be deleted once it has run history.
    plan_id uuid NOT NULL REFERENCES ocmer.test_plans(plan_id) ON DELETE RESTRICT,
    -- Uses the dashboard's run statuses (RunStatus in backend/src/ocmer/api/schemas/runs.py)
    -- instead of the spec's Queued/Provisioning/Running/Completed/Failed/TornDown,
    -- so the API can return this column as-is.
    status varchar(30) NOT NULL DEFAULT 'pending',
    started_at timestamptz,
    completed_at timestamptz,
    provision_duration_ms integer,
    teardown_duration_ms integer,
    -- Added for OCMER: copied when the run is created, so old runs still show
    -- what they ran with even if the plan or template changes later.
    scenario_title_snapshot varchar(150) NOT NULL,
    template_key_snapshot varchar(100) NOT NULL,
    environment_settings_snapshot jsonb NOT NULL DEFAULT '{}'::jsonb,
    -- Added for OCMER: resource use, cleanup check and kill switch (dashboard API).
    -- NULL means "not recorded", not zero.
    peak_cpu_percent numeric(6, 3),
    peak_memory_mb numeric(12, 3),
    cleanup_status varchar(20),
    cleanup_error text,
    killed_by varchar(100),
    killed_at timestamptz,
    kill_reason text,
    created_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT scenario_executions_run_key_format CHECK (run_key ~ '^[A-Za-z0-9][A-Za-z0-9._-]*$'),
    CONSTRAINT scenario_executions_status_valid
        CHECK (status IN ('pending', 'running', 'passed', 'failed', 'killed', 'error')),
    CONSTRAINT scenario_executions_times_ordered
        CHECK (completed_at IS NULL OR started_at IS NULL OR completed_at >= started_at),
    CONSTRAINT scenario_executions_durations_nonnegative
        CHECK (COALESCE(provision_duration_ms, 0) >= 0 AND COALESCE(teardown_duration_ms, 0) >= 0),
    CONSTRAINT scenario_executions_settings_object
        CHECK (jsonb_typeof(environment_settings_snapshot) = 'object'),
    CONSTRAINT scenario_executions_cpu_range
        CHECK (peak_cpu_percent IS NULL OR peak_cpu_percent BETWEEN 0 AND 100),
    CONSTRAINT scenario_executions_memory_nonnegative
        CHECK (peak_memory_mb IS NULL OR peak_memory_mb >= 0),
    CONSTRAINT scenario_executions_cleanup_valid
        CHECK (cleanup_status IS NULL OR cleanup_status IN ('verified', 'failed')),
    -- Either all three kill fields are filled in or none are.
    CONSTRAINT scenario_executions_kill_consistent
        CHECK ((killed_by IS NULL) = (killed_at IS NULL) AND (killed_at IS NULL) = (kill_reason IS NULL))
);

CREATE INDEX IF NOT EXISTS idx_executions_plan ON ocmer.scenario_executions (plan_id, status);
-- Added for OCMER: the runs list is newest first.
CREATE INDEX IF NOT EXISTS idx_executions_started
    ON ocmer.scenario_executions (started_at DESC NULLS LAST, run_key);

-- Added for OCMER (not in the spec): one result per test case per run.
-- The test case details are copied in when the run is created, so a run's
-- results don't change if someone edits the test case afterwards.
CREATE TABLE IF NOT EXISTS ocmer.execution_test_results (
    execution_id uuid NOT NULL REFERENCES ocmer.scenario_executions(execution_id) ON DELETE CASCADE,
    test_case_key varchar(100) NOT NULL,
    execution_order integer NOT NULL,
    action text NOT NULL,
    expected_outcome text NOT NULL,
    actual_outcome text,
    result varchar(20) NOT NULL DEFAULT 'pending',
    duration_seconds numeric(12, 3),
    PRIMARY KEY (execution_id, test_case_key),
    CONSTRAINT execution_test_results_order_unique UNIQUE (execution_id, execution_order),
    CONSTRAINT execution_test_results_order_positive CHECK (execution_order > 0),
    CONSTRAINT execution_test_results_result_valid
        CHECK (result IN ('pending', 'pass', 'fail', 'not_run', 'error')),
    CONSTRAINT execution_test_results_duration_nonnegative
        CHECK (duration_seconds IS NULL OR duration_seconds >= 0)
);

-- Timestamped events captured during a run. Attacker actions shown on the
-- dashboard are stored here with event_type 'AttackerAction'.
CREATE TABLE IF NOT EXISTS ocmer.execution_telemetry_logs (
    log_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    execution_id uuid NOT NULL REFERENCES ocmer.scenario_executions(execution_id) ON DELETE CASCADE,
    "timestamp" timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    event_type varchar(50) NOT NULL,
    component_id uuid REFERENCES ocmer.target_components(component_id) ON DELETE SET NULL,
    -- Added for OCMER: which test case the event belongs to, if any (e.g. "tc-01").
    test_case_key varchar(100),
    -- For attacker actions this holds {"action": ..., "detail": ...}.
    log_data jsonb NOT NULL DEFAULT '{}'::jsonb,
    is_observable boolean NOT NULL DEFAULT TRUE,
    -- 'AttackerAction' is added for OCMER; the other four come from the spec.
    CONSTRAINT execution_telemetry_logs_type_valid
        CHECK (event_type IN ('NetworkFlow', 'ProcessCreate', 'FileWrite', 'GuardrailViolation', 'AttackerAction')),
    CONSTRAINT execution_telemetry_logs_data_object CHECK (jsonb_typeof(log_data) = 'object')
);

CREATE INDEX IF NOT EXISTS idx_telemetry_execution
    ON ocmer.execution_telemetry_logs (execution_id, "timestamp");
CREATE INDEX IF NOT EXISTS idx_telemetry_event_type
    ON ocmer.execution_telemetry_logs (event_type);

-- Summary scores worked out after a run finishes. One row per run at most.
CREATE TABLE IF NOT EXISTS ocmer.evaluation_metrics (
    metric_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    execution_id uuid NOT NULL UNIQUE
        REFERENCES ocmer.scenario_executions(execution_id) ON DELETE CASCADE,
    execution_success boolean NOT NULL,
    operational_timing_ms integer NOT NULL,
    blast_radius_score numeric(5, 2),
    recovery_time_sec integer NOT NULL,
    repeatability_score numeric(3, 2),
    telemetry_footprint_count integer NOT NULL DEFAULT 0,
    CONSTRAINT evaluation_metrics_timing_nonnegative CHECK (operational_timing_ms >= 0),
    CONSTRAINT evaluation_metrics_blast_range CHECK (blast_radius_score BETWEEN 0 AND 100),
    CONSTRAINT evaluation_metrics_recovery_nonnegative CHECK (recovery_time_sec >= 0),
    CONSTRAINT evaluation_metrics_repeatability_range CHECK (repeatability_score BETWEEN 0 AND 1),
    CONSTRAINT evaluation_metrics_footprint_nonnegative CHECK (telemetry_footprint_count >= 0)
);

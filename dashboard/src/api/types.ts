// TypeScript types for the dashboard API contract (task 5.1.4).
//
// These describe the JSON the backend sends and receives, so the client (client.ts), the mock
// API (mock.ts), the stores and the pages all agree on field names and types, and the type
// check (npm run type-check, also part of npm run build) catches code that uses a field the API
// doesn't have or forgets that a value can be null.
//
// They are written by hand to match the backend's schemas in
// backend/src/ocmer/api/schemas (runs.py, ranges.py, saved_scenarios.py and, for Scenario,
// scenarios.py) and, for OllamaStatus,
// backend/src/ocmer/api/routes/ollama.py, which are the source of truth; the contract and its
// decisions are described in docs/api/dashboard-api.md. When the backend schemas change, update
// these types and the mock fixtures (src/mocks/fixtures) to match.
//
// Conventions used by every type:
// - Timestamps are UTC ISO 8601 strings, for example "2026-10-05T14:02:11Z". They stay strings;
//   convert them to Date objects only where a page needs to format or compare them.
// - Durations are in seconds.
// - A null measurement means it was not recorded, not zero, so pages show "Not recorded" (or
//   "Not measured yet" while the run is active).
//
// A "run" is one execution of an approved scenario against a target environment: the Testing
// Center creates the environment from a target template, executes the scenario's test cases,
// records the results and tears the environment down. It is what the dashboard lists, opens,
// compares and kills. See the docstring in schemas/runs.py for the full lifecycle.

/**
 * Where a run is in its lifecycle. Only pending and running runs can be killed.
 *
 * - pending: run record created; the environment has not started yet.
 * - running: the environment is up and test cases are executing.
 * - passed: at least one test case, and every test case passed.
 * - failed: a test case failed, errored or did not run, or there were no results.
 * - killed: stopped early by an operator with the kill switch.
 * - error: the system failed, for example the environment could not be created.
 *
 * A finished run gets the first status that applies, in this order: killed, error, failed,
 * passed. Missing results never count as success.
 */
export type RunStatus = 'pending' | 'running' | 'passed' | 'failed' | 'killed' | 'error'

/**
 * Result of one test case. A test case that did not complete is never pass.
 *
 * - pending: waiting to execute; only appears while the run is pending or running.
 * - pass / fail: the observed outcome matched / did not match the expected outcome.
 * - not_run: never executed because the run ended first, for example it was killed.
 * - error: the test case could not be evaluated.
 */
export type TestCaseOutcome = 'pending' | 'pass' | 'fail' | 'not_run' | 'error'

/**
 * Result of the check that runs after a run's environment is torn down.
 *
 * - verified: teardown left no containers, networks or volumes behind.
 * - failed: resources were still present after teardown (see RunDetail.cleanup_error).
 */
export type CleanupStatus = 'verified' | 'failed'

/**
 * One run as shown in the runs list. Returned as an array, newest first, by
 * GET /api/runs (client listRuns). RunDetail extends it with everything the detail page shows.
 */
export interface RunSummary {
  /** Unique run ID assigned when the run record is created. */
  run_id: string
  /** ID of the scenario this run executed. */
  scenario_id: string
  /** Human-readable scenario name, shown in the runs list and run detail header. */
  scenario_name: string
  /** Target template the environment was created from, e.g. "linux-basic" (Epic 1 catalog). */
  target_template: string
  status: RunStatus
  /** When the run started; null while it is pending. */
  started_at: string | null
  /** When the run ended; null while it is pending or running. */
  ended_at: string | null
  /** Seconds from start to end, or to now for a running run; null if not started. */
  duration_seconds: number | null
}

/**
 * Result of one test case from the run's scenario. RunDetail.test_cases lists every test case
 * in the scenario, in scenario order, from the moment the run is created; ones that haven't
 * executed yet are pending. Shown in the test case results table on the run detail page.
 */
export interface TestCaseResult {
  /** Stable test case ID from the scenario file; attacker events refer to it. */
  test_case_id: string
  /** What the test case does, as written in the scenario file. */
  action: string
  /** What should happen, as written in the scenario file. */
  expected_outcome: string
  /** What was observed; null if the test case has not run or did not run. */
  actual_outcome: string | null
  result: TestCaseOutcome
  /** How long the test case took; null if it has not run or did not run. */
  duration_seconds: number | null
  /**
   * How each of its steps turned out, in order (2.6.4): an empty list for a test case with no steps;
   * null (or missing) until the test case has run, when the run ended before it ran, and for runs
   * from before step results were saved.
   */
  steps?: StepResult[] | null
}

/**
 * How one of a test case's steps turned out (2.6.4).
 *
 * - pass / fail: it ran, and its pass check passed / didn't.
 * - error: it couldn't run or finish (no container, out of time, too much output, Docker failed).
 * - not_run: an earlier step ended its test case, so it wasn't run.
 */
export type StepOutcome = 'pass' | 'fail' | 'error' | 'not_run'

/** How one of a test case's steps turned out in a run (2.6.4): TestCaseResult.steps. */
export interface StepResult {
  /** The step's number in its test case, from 1. */
  number: number
  /** The command the step runs. */
  command: string
  /** Where it runs: the run's first target, or its tool container. */
  run_in: 'target' | 'tool'
  result: StepOutcome
  /** The container it ran in; null if it didn't run. */
  container: string | null
  /** The command's exit code; null if it didn't run or didn't finish. */
  exit_code: number | null
  /** How long it took; null if it didn't run. */
  duration_seconds: number | null
  /** How it ended, in words, e.g. "Passed: ended with exit code 0, as expected (0.3 s)."; null if it didn't run. */
  summary: string | null
  /** The end of its standard output; null if it printed none. */
  output: string | null
  /** The end of its error output; null if it printed none. */
  errors: string | null
}

/** The profiles a run's targets can get. default is another name for baseline. */
export type Profile = 'baseline' | 'default' | 'lab'

/**
 * Settings for one run in place of its scenario's own (5.8.3): sent with POST
 * /api/scenarios/{scenario_id}/runs, or one of several to compare (5.8.4). Leave one out, or send
 * null, to keep the scenario's own. The tool image is always the scenario's.
 */
export interface RunSettings {
  /**
   * The target template the run's targets are built from (1.8.1), e.g. "linux-ssh": one of those the
   * scenario format lists under target_template (getScenarioSchema). Any other is refused with a 422
   * that names them. The run's own target_template then says what it was built as.
   */
  target_template?: string | null
  profile?: Profile | null
  /** How many targets the run starts, 1 to 5. */
  replicas?: number | null
}

/** The runs POST /api/scenarios/{scenario_id}/runs/compare created, pending, in the order of the settings (5.8.4). */
export interface RunsToCompare {
  runs: RunSummary[]
}

/**
 * One run with everything the run detail page shows. Returned by GET /api/runs/{run_id}
 * (client getRun). Includes every RunSummary field.
 */
export interface RunDetail extends RunSummary {
  /**
   * The settings the scenario asks for, copied onto the run when it's created, with profile and
   * replicas set to the values used for its environment (4.5.1), e.g.
   * { "profile": "baseline", "replicas": "1", "tool_image": "alpine:3.20", "ssh_password_auth": "yes" }.
   * Only those three change the environment so far, so the run page says the others aren't applied.
   * Two runs of the same template can differ here, which is how run comparison and failure tracing
   * will show which environment change broke a test.
   */
  environment_config: Record<string, string>
  /**
   * Highest CPU use during the run, as Docker reports it: percent of one CPU core, added up
   * across the run's containers, so it can exceed 100 (200 means two full cores). Null if not
   * recorded.
   */
  peak_cpu_percent: number | null
  /** Highest memory use during the run in MB, added up across the run's containers; null if not recorded. */
  peak_memory_mb: number | null
  /** Result of the post-teardown check; null until teardown has been verified. */
  cleanup_status: CleanupStatus | null
  /** When cleanup failed, what was left behind or why verification failed; otherwise null. */
  cleanup_error: string | null
  /**
   * Who used the kill switch; null unless the run was killed. The kill endpoint saves the three
   * kill fields before it tears the environment down, so a pending or running run also has them
   * while a kill is in progress.
   */
  killed_by: string | null
  /** When the kill was requested; null unless the run was killed or is being killed. */
  killed_at: string | null
  /** Why the run was killed; null unless the run was killed or is being killed. */
  kill_reason: string | null
  /**
   * Why the run ended as error, e.g. that its environment couldn't be started. Null for every
   * other status, and for an error run that recorded no reason.
   */
  error_reason: string | null
  test_cases: TestCaseResult[]
}

/**
 * One timestamped attacker action from the run's event log. Returned as an array, oldest first,
 * by GET /api/runs/{run_id}/events (client listRunEvents), and shown in the event log panel on
 * the run detail page.
 */
export interface AttackerEvent {
  timestamp: string
  run_id: string
  /** Test case the action belongs to, when applicable. */
  test_case_id: string | null
  /** Short name of the action. */
  action: string
  /** More information about the action, when available. */
  detail: string | null
}

/**
 * Body sent with POST /api/runs/{run_id}/kill (client killRun) when an operator confirms the
 * kill switch.
 */
export interface KillRequest {
  /** Why the run is being stopped; required, 1 to 500 characters. */
  reason: string
  /** Who is stopping it; the backend uses "operator" when omitted, until there are user accounts. */
  requested_by?: string
}

/**
 * Returned by POST /api/runs/{run_id}/kill (client killRun) once the run is killed and its
 * environment torn down. Fetch the run again to see its cleanup result and test cases.
 */
export interface KillResponse {
  run_id: string
  /**
   * killed, or still pending or running when another kill request for the run is stopping it;
   * the kill record is then that request's.
   */
  status: RunStatus
  killed_by: string
  /** When the kill was requested. */
  killed_at: string
  kill_reason: string
}

/**
 * A range's overall state, as the environment lifecycle (Epic 1) reports it.
 *
 * - running: every container is running.
 * - created: every container is created and has never started.
 * - stopped: every container is stopped, or created.
 * - partial: container states are mixed, or the network is there without containers.
 * - missing: in the range registry, but its containers and network are gone.
 */
export type RangeStatus = 'running' | 'created' | 'stopped' | 'partial' | 'missing'

/**
 * One range as shown in the System page's table. Returned as an array, the ones that need attention
 * first, by GET /api/ranges (client listRanges). RangeDetail extends it.
 *
 * A range is a target environment. A run's range has the run's ID as its range ID; any other range
 * was made by hand.
 */
export interface RangeSummary {
  range_id: string
  status: RangeStatus
  container_count: number
  /** Target profile from the range registry, e.g. "baseline"; "unknown" for a range not in it. */
  profile: string
  /** The run this range belongs to; null if no run has this ID. */
  run_id: string | null
  /** That run's status; null if no run has this ID. */
  run_status: RunStatus | null
  /** Why this range needs attention, e.g. its run has finished; null if it doesn't. */
  flag: string | null
}

/** One container of a range. */
export interface RangeContainer {
  name: string
  /** running, stopped, or Docker's own word for any other state, e.g. created. */
  status: string
}

/** A range's private network. */
export interface RangeNetwork {
  name: string
  exists: boolean
}

/**
 * One range with its resources. Returned by GET /api/ranges/{range_id} (client getRange). Includes
 * every RangeSummary field.
 */
export interface RangeDetail extends RangeSummary {
  /** The times come from the range registry, so they're null for a range not in it. */
  created_at: string | null
  last_started_at: string | null
  last_stopped_at: string | null
  containers: RangeContainer[]
  network: RangeNetwork
  /**
   * Current CPU use, as Docker reports it: percent of one CPU core, added up across the range's
   * containers, so it can exceed 100. Null if the range isn't running or couldn't be measured.
   */
  cpu_percent: number | null
  /** Current memory use in MB, added up across the containers; null as for cpu_percent. */
  memory_mb: number | null
}

/**
 * How many saved scenarios have each approval status, including 0. Returned by
 * GET /api/scenarios/approval-counts (client getApprovalCounts).
 */
export interface ApprovalCounts {
  approved: number
  pending_approval: number
  rejected: number
}

/**
 * Whether a saved scenario can be run (5.5.1). Only an approved one can.
 *
 * - pending_approval: an AI draft waiting for a person to approve or reject it.
 * - approved: can be run. A scenario a person wrote is approved when it's saved.
 * - rejected: can never be run.
 */
export type ApprovalStatus = 'pending_approval' | 'approved' | 'rejected'

/**
 * One saved scenario as shown in the Scenarios list (5.5.6). Returned as an array, oldest first, by
 * GET /api/scenarios (client listScenarios).
 */
export interface ScenarioSummary {
  scenario_id: string
  scenario_name: string
  /** Target template the scenario's environment is created from, e.g. "linux-basic". */
  target_template: string
  approval_status: ApprovalStatus
  /** How many runs it has had. Only a scenario with none can be deleted. */
  run_count: number
}

/**
 * One command a test case runs, and how to tell it passed (2.6.1). It passes when the command exits
 * with expected_exit_code and, if expected_output is set, its output contains that text.
 */
export interface ScenarioTestStep {
  /** The kind of step. Only CLI_COMMAND so far: a shell command run inside a container of the run. */
  action_type: 'CLI_COMMAND'
  /** The command, run with sh -c in the container run_in names. */
  command: string
  /** The exit code that counts as a pass, 0 to 255. */
  expected_exit_code: number
  /** Text the command's standard output must contain, as written. Left out when the step has none. */
  expected_output?: string
  /** How long the command may run, in seconds, 1 to 600. Left out for the default (utils/scenarioSteps.ts). */
  timeout_seconds?: number
  /**
   * Where the command runs (2.6.2): a target, as root ("target", or left out), or the scenario's tool
   * container ("tool"), which needs environment_config.tool_image.
   */
  run_in?: 'target' | 'tool'
}

/** One test case in a scenario: what to do, and what should happen. */
export interface ScenarioTestCase {
  /** Stable ID within the scenario, e.g. "tc-01"; a run's test case results use the same IDs. */
  test_case_id: string
  action: string
  expected_outcome: string
  /**
   * The commands that check it, in order (2.6.1). Left out when it has none: a run then records the
   * test case as not run.
   */
  steps?: ScenarioTestStep[]
}

/**
 * A scenario as saved, in the scenario file format (2.1.1): the shape POST /api/scenarios takes.
 * Part of SavedScenarioDetail.
 */
export interface Scenario {
  scenario_format_version: string
  scenario_id: string
  scenario_name: string
  description: string | null
  target_template: string
  vulnerability: {
    /** Catalog ID, e.g. "OCMER-SSH-001"; null when the scenario names none. */
    id: string | null
    name: string
    version: string
  }
  /** The environment settings the scenario asks for, as name-value pairs. */
  environment_config: Record<string, string>
  test_cases: ScenarioTestCase[]
}

/**
 * A saved scenario's approval status, and who decided it, when and why (5.5.1). Part of
 * SavedScenarioDetail; approving or rejecting a scenario answers the same shape.
 */
export interface PlanDecision {
  scenario_id: string
  approval_status: ApprovalStatus
  /** null for a scenario a person wrote and saved, which is approved without a review. */
  decided_by: string | null
  /** When it was decided; null when decided_by is. */
  decided_at: string | null
  /** Why it was rejected, or the note left with an approval. */
  reason: string | null
}

/**
 * Body sent with POST /api/scenarios/{scenario_id}/approve (client approveScenario) when an operator
 * approves a scenario on its review page (5.5.3). Both fields are optional. The backend removes
 * spaces at either end, and answers 422 for a field that is then empty, so leave a field out rather
 * than sending it empty.
 */
export interface ApproveRequest {
  /** Who is approving, 1 to 100 characters; the backend uses "operator" when it's left out. */
  decided_by?: string
  /** A note to keep with the approval, 1 to 500 characters. */
  reason?: string
}

/**
 * Body sent with POST /api/scenarios/{scenario_id}/reject (client rejectScenario) when an operator
 * rejects a scenario on its review page (5.5.3).
 */
export interface RejectRequest {
  /** Who is rejecting, 1 to 100 characters; the backend uses "operator" when it's left out. */
  decided_by?: string
  /** Why the scenario is rejected; required, 1 to 500 characters. */
  reason: string
}

/**
 * One saved scenario with its approval decision. Returned by GET /api/scenarios/{scenario_id}
 * (client getScenario).
 */
export interface SavedScenarioDetail {
  scenario: Scenario
  approval: PlanDecision
  /**
   * Where it came from, when Draft with AI made it (3.7); null for a scenario a person wrote. Mock
   * fixtures from before 3.7 leave it out.
   */
  ai?: DraftOriginInfo | null
}

/**
 * How Draft with AI makes a draft (3.7): copied from one of the AI planner's approved templates
 * ("template"), or written by the AI for a goal in the operator's own words ("write").
 */
export type DraftMode = 'template' | 'write'

/**
 * Something a reviewer should look at in one step of a draft the AI wrote (3.7). A hint, not a refusal.
 * Part of DraftOriginInfo.
 */
export interface StepFlag {
  test_case_id: string
  /** The step's number in its test case, from 1. */
  step: number
  /**
   * no_check: the command can't fail and there's no expected text. reads_only: it only reads, with no
   * expected text. prints_expected: the expected text is in a command that prints it. grep_finds_itself:
   * ps piped to grep. missing_command: it runs a command its container doesn't have. changes_target: it
   * changes the target.
   */
  kind: 'no_check' | 'reads_only' | 'prints_expected' | 'grep_finds_itself' | 'missing_command' | 'changes_target'
  /** What to look at, in words. */
  message: string
}

/** Where an AI draft came from (3.7). Part of SavedScenarioDetail. */
export interface DraftOriginInfo {
  mode: DraftMode
  /** The goal it was drafted for, as typed. */
  goal: string
  /** The Ollama model that drafted it. */
  model: string
  /** The template it was copied from; null for a draft the AI wrote. */
  template_id: string | null
  /** For a draft the AI wrote: what a reviewer should look at, step by step. Empty otherwise. */
  flags: StepFlag[]
}

/**
 * How a draft did when it was tried once on a temporary range (3.7). Returned by
 * POST /api/scenarios/{scenario_id}/trial (client tryScenario) when the review page's Try it is selected.
 * Nothing about it is saved.
 */
export interface ScenarioTrial {
  scenario_id: string
  /** The temporary range it ran on (trial-...), removed again when the trial ended. */
  range_id: string
  /** Whether every test case passed. */
  passed: boolean
  /** Each test case's result, in the scenario's order, in the shape a run's test case results have. */
  test_cases: TestCaseResult[]
  /** Why the temporary range couldn't be started; null when it started. */
  error: string | null
  /** verified when nothing of the temporary range was left, failed otherwise. */
  cleanup_status: CleanupStatus
  /** What was left behind, or why that couldn't be checked. */
  cleanup_error: string | null
}

/**
 * A scenario the New scenario form (5.5.2) can start from. Returned, in a list, by
 * GET /api/scenarios/examples (client listExampleScenarios): the example files first, then the AI
 * planner's templates. Each one passes the scenario check.
 */
export interface ExampleScenario {
  /** The example file's name without .json, e.g. "minimal-baseline", or the AI template's template_id. */
  example_id: string
  /** example_file for a file in data/examples/valid/, ai_template for one of the AI planner's templates. */
  source: 'example_file' | 'ai_template'
  /** The example, in the shape POST /api/scenarios takes. A description or vulnerability ID it hasn't got is left out. */
  scenario: Scenario
  /**
   * For an AI template: the goals the AI planner drafts it for, which the New scenario page's Draft with
   * AI offers (POST /api/scenarios/drafts). Left out for an example file.
   */
  supported_goals?: string[]
}

/**
 * The scenario that was just saved. Returned by POST /api/scenarios (client saveScenario) when the
 * New scenario form (5.5.2) saves a scenario. A scenario a person wrote is saved approved.
 */
export interface SavedScenario {
  scenario_id: string
  scenario_name: string
  approval_status: ApprovalStatus
}

/**
 * The AI draft that was just saved, waiting for approval. Returned by POST /api/scenarios/drafts (client
 * draftScenario) when Draft with AI on the New scenario page (5.5.2) has the AI planner draft one, or
 * the AI write one (3.7). Its ID and name are the AI's, with -2 or (2) and so on added when a saved
 * scenario already has them.
 */
export interface SavedDraft extends SavedScenario {
  /** How it was drafted: copied from a template, or written by the AI. */
  mode: DraftMode
  /** The AI catalog template it was copied from, e.g. "linux-basic-os-check"; null for one the AI wrote. */
  template_id: string | null
  /** The Ollama model that drafted it. */
  model: string
}

/**
 * One problem with a scenario, and its field. The API's 422 for an invalid scenario (ScenarioInvalid)
 * lists one per problem; the client puts them on ApiError.errors.
 */
export interface FieldError {
  /** The field, e.g. "test_cases[0].action" or "environment_config.profile"; "<root>" for the whole scenario. */
  path: string
  message: string
  /** The kind of problem, e.g. missing, string_too_short or unknown_target_template. */
  type: string
}

/**
 * One part of the scenario format, in JSON Schema (2020-12). Only the keywords the New scenario form
 * reads are listed. A part that uses any other keyword that shapes what it holds (oneOf, for example)
 * is one the form can't draw yet.
 */
export interface SchemaNode {
  /** A reference to another part, e.g. "#/$defs/test_case". */
  $ref?: string
  type?: string | string[]
  title?: string
  /** Shown as the field's help text. */
  description?: string
  properties?: Record<string, SchemaNode>
  required?: string[]
  additionalProperties?: boolean | SchemaNode
  items?: SchemaNode
  minItems?: number
  maxItems?: number
  minLength?: number
  maxLength?: number
  pattern?: string
  const?: unknown
  enum?: unknown[]
  minimum?: number
  maximum?: number
  default?: unknown
  /** The first one is shown as the field's hint. */
  examples?: unknown[]
  [keyword: string]: unknown
}

/**
 * The scenario format, data/scenario.schema.json: what a scenario can hold, and the rules saving
 * checks it against. Returned by GET /api/scenarios/schema (client getScenarioSchema). The New
 * scenario form (5.5.2) is drawn from it.
 */
export interface ScenarioSchema extends SchemaNode {
  /** Parts that others refer to with $ref, e.g. test_case. */
  $defs?: Record<string, SchemaNode>
}

/**
 * Whether the AI planner's Ollama service answered. Returned by GET /api/ollama/status (client
 * getOllamaStatus). When Ollama can't be reached, the API answers with an error instead.
 */
export interface OllamaStatus {
  connected: boolean
  /** The model the backend is configured to use, e.g. "llama3.2:3b". */
  model: string
  /** Whether that model is installed in Ollama. */
  model_available: boolean
}

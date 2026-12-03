// Mock API for the dashboard (task 5.1.4).
//
// Answers API requests from the sample responses in src/mocks/fixtures (task 5.1.2), without
// any network requests, so the dashboard can run without the backend. It is used only when
// mock mode is on: client.ts loads this module from its request() function when isMockMode is
// true (npm run dev). Production builds never load it, so neither this code nor the fixtures
// are included in them.
//
// It answers like the real API would: the same paths, the same response shapes and the same
// error status codes, thrown as the same ApiError the real client throws. Stores and pages
// therefore behave the same whether mock mode is on or off.
//
// The fixture files mirror the API paths:
//   GET  /api/runs                    -> runs.json
//   GET  /api/runs/{run_id}           -> runs/{run_id}.json
//   GET  /api/runs/{run_id}/events    -> runs/{run_id}/events.json
//   POST /api/runs/{run_id}/kill      -> built from the run's fixture (see mockKill)
//   GET  /api/ranges                  -> ranges.json
//   GET  /api/ranges/{range_id}       -> ranges/{range_id}.json
//   GET  /api/scenarios               -> scenarios.json, filtered by ?approval_status= (see mockScenarioList)
//   GET  /api/scenarios/{scenario_id} -> scenarios/{scenario_id}.json
//   GET  /api/scenarios/approval-counts -> scenarios/approval-counts.json
//   GET  /api/scenarios/schema        -> the repo's own data/scenario.schema.json, with TARGET_TEMPLATES listed (see servedSchema)
//   GET  /api/scenarios/examples      -> the repo's own example files and AI templates (see mockExamples)
//   POST /api/scenarios               -> checked and added to the fixtures (see mockSave)
//   POST /api/scenarios/drafts        -> the AI template for the goal, or with mode "write" a fixed draft the AI
//                                        "wrote", added to the fixtures waiting for approval (see mockDraft)
//   POST /api/scenarios/{scenario_id}/runs -> built from the scenario's fixture (see mockStartRun)
//   POST /api/scenarios/{scenario_id}/runs/compare -> one run per settings, built as above (see mockRunsToCompare)
//   POST /api/scenarios/{scenario_id}/approve and /reject -> recorded on the scenario's fixture (see mockDecide)
//   POST /api/scenarios/{scenario_id}/trial -> built from the scenario's fixture: every step passes (see mockTrial)
//   GET  /api/ollama/status           -> ollama/status.json
//
// The only state the mock keeps is kills, started runs, decisions and saved scenarios: a successful
// kill marks the run killed and removes its range in memory (see markKilled), Run on a scenario adds
// a pending run in memory (see addRun), Approve or Reject records the decision in memory (see
// recordDecision), and Save or Draft with AI on the New scenario page adds the scenario in memory (see
// addScenario), so all four can be demonstrated. Reloading the page restores the fixture files' data. To change
// the sample data, edit the fixture files and follow the rules in src/mocks/fixtures/README.md.

// The scenario format: the same file the backend serves and checks scenarios against, so mock mode
// never offers a field the backend wouldn't accept. Vite serves it although it's outside dashboard/,
// because this module imports it. The examples to start from are the backend's too: the AI planner's
// template catalog, and the example files (below).
import scenarioSchemaFile from '../../../data/scenario.schema.json'
import aiCatalogFile from '../../../data/ai/approved-templates.json'
import { checkValue, repeatedTestCaseIds } from '@/utils/scenarioFormat'
import { MAX_SETTINGS, settingsKey, settingsOf, type ChosenSettings } from '@/utils/runSettings'
import { ApiError } from './client'
import type {
  ApprovalCounts,
  ApprovalStatus,
  ApproveRequest,
  DraftMode,
  DraftOriginInfo,
  ExampleScenario,
  FieldError,
  KillRequest,
  KillResponse,
  PlanDecision,
  Profile,
  RangeSummary,
  RunDetail,
  RunSettings,
  RunsToCompare,
  RunSummary,
  SavedDraft,
  SavedScenario,
  SavedScenarioDetail,
  Scenario,
  ScenarioSchema,
  ScenarioSummary,
  ScenarioTrial,
  StepResult,
} from './types'

/** The scenario format, as its file has it. GET /api/scenarios/schema answers it with the templates listed (servedSchema). */
const SCENARIO_SCHEMA = scenarioSchemaFile as ScenarioSchema

/**
 * The example files the backend offers to start from, data/examples/valid/*.json, by file path, e.g.
 * "../../../data/examples/valid/minimal-baseline.json". Bundled with this module, as the fixtures are.
 */
const exampleFiles = import.meta.glob<unknown>('../../../data/examples/valid/*.json', {
  eager: true,
  import: 'default',
})

/**
 * Every fixture file, loaded when this module loads. Vite's import.meta.glob finds the files at
 * build time and bundles them with this module. Keys are file paths relative to this file, for
 * example "../mocks/fixtures/runs/run-0001.json"; values are the parsed JSON.
 */
const fixtures = import.meta.glob<unknown>('../mocks/fixtures/**/*.json', {
  eager: true,
  import: 'default',
})

/**
 * Simulated network delay for every mock response, so loading spinners and loading states are
 * visible and testable in mock mode (they would flash by too quickly otherwise).
 */
const DELAY_MS = 300

/**
 * Runs whose kill fails with 502, as when Docker isn't running, so mock mode can show a failed
 * kill (5.4.3): the dialog shows the backend's message and the run stays active.
 */
const KILL_UNAVAILABLE_RUNS = new Set(['run-0006'])

/**
 * The backend's message for that 502: KILL_UNAVAILABLE in
 * backend/src/ocmer/api/schemas/run_examples.py.
 */
const KILL_UNAVAILABLE =
  "The run's environment couldn't be reached, so the run wasn't stopped. " +
  'Check that Docker is running, then try again.'

/**
 * Ranges whose details fail with 502, as when Docker stops responding after the list has loaded, so
 * mock mode can show the details panel's error (5.11.2) with the table still in place.
 */
const UNREACHABLE_RANGES = new Set(['run-0006'])

/**
 * The backend's message for that 502: RANGES_UNAVAILABLE in
 * backend/src/ocmer/api/schemas/range_examples.py.
 */
const RANGES_UNAVAILABLE =
  "Docker couldn't be reached, so the ranges can't be shown. " +
  'Check that Docker is running and that the backend has access to it, then try again.'

/**
 * Scenarios whose run can't be started, as when the database can't be reached, so mock mode can
 * show the Run button's error message (5.5.4). No run is created.
 */
const RUN_UNAVAILABLE_SCENARIOS = new Set(['scn-c'])

/**
 * Scenarios whose approval or rejection fails, as when the database can't be reached, so mock mode
 * can show the review page's error message (5.5.3). Nothing is recorded.
 */
const DECISION_UNAVAILABLE_SCENARIOS = new Set(['scn-f'])

/**
 * Scenario IDs whose save fails, as when the database can't be reached, so mock mode can show the New
 * scenario page's error message (5.5.2). Nothing is saved.
 */
const SAVE_UNAVAILABLE_IDS = new Set(['scn-unavailable'])

/**
 * The backend's message for those 503s: DATABASE_UNAVAILABLE in
 * backend/src/ocmer/api/schemas/run_examples.py.
 */
const DATABASE_UNAVAILABLE = 'The database is not reachable.'

/**
 * The target templates a scenario can name, as the backend checks them (EPIC1_TEMPLATE_CATALOG in
 * backend/src/ocmer/services/scenario_validation.py): the target types in
 * backend/src/ocmer/services/target_types.py (1.8.1). The format is served with them as
 * target_template's allowed values (servedSchema), so the New scenario form offers only these.
 * scn-c's linux-hardened isn't one, so a request that names it is refused, as the backend refuses it.
 */
const TARGET_TEMPLATES = ['linux-basic', 'linux-ssh']

/**
 * Scenario IDs that name a page, which saving refuses in any mix of capitals (RESERVED_SCENARIO_IDS in
 * backend/src/ocmer/api/routes/scenarios.py).
 */
const RESERVED_SCENARIO_IDS = new Set(['new', 'schema', 'approval-counts', 'examples'])

/**
 * How much longer Draft with AI takes than other requests in mock mode, so its "Drafting" state shows.
 * The real AI planner takes from a few seconds to a minute or two.
 */
const DRAFT_DELAY_MS = 1200

/** The AI planner's message for a goal none of its templates supports (UnsupportedGoalError, Epic 3). */
const UNSUPPORTED_GOAL = 'The goal is not supported by the available scenario templates.'

/**
 * The draft the AI "writes" in mock mode for any goal (3.7), as the backend's WRITTEN_DRAFT_DETAIL
 * example has it (backend/src/ocmer/api/schemas/scenario_examples.py): its second step only reads the
 * file, so the review page flags it (WRITTEN_DRAFT_FLAGS).
 */
const WRITTEN_DRAFT: Scenario = {
  scenario_format_version: '1.0',
  scenario_id: 'scn-lab-hostname-check',
  scenario_name: 'Lab hostname check',
  description: null,
  target_template: 'linux-basic',
  vulnerability: { id: null, name: 'Target configuration audit', version: '1.0' },
  environment_config: { profile: 'lab', replicas: '1' },
  test_cases: [
    {
      test_case_id: 'tc-lab-hostname',
      action: "Look for the lab hostname in the target's configuration file.",
      expected_outcome: 'The file names ocmer-lab-target.',
      steps: [
        {
          action_type: 'CLI_COMMAND',
          command: "grep -q 'hostname=ocmer-lab-target' /etc/ocmer/config/target.conf",
          expected_exit_code: 0,
          timeout_seconds: 10,
        },
        {
          action_type: 'CLI_COMMAND',
          command: 'cat /etc/ocmer/config/target.conf',
          expected_exit_code: 0,
          timeout_seconds: 10,
        },
      ],
    },
  ],
}

const WRITTEN_DRAFT_FLAGS: DraftOriginInfo['flags'] = [
  {
    test_case_id: 'tc-lab-hostname',
    step: 2,
    kind: 'reads_only',
    message: 'Only checks that it can read this: nothing it says is checked.',
  },
]

/**
 * In mock mode the AI refuses a goal about SSH when it writes a draft, as the real one should: the
 * target has no SSH server (DRAFT_REFUSED in backend/src/ocmer/api/schemas/scenario_examples.py).
 */
const REFUSED_WRITE =
  "The AI says this target can't check the goal: The target has no SSH server and can't install one, so no " +
  "command here can check how it's configured."

/** How much longer a trial takes than other requests in mock mode, so its "Trying" state shows. */
const TRIAL_DELAY_MS = 1500

/**
 * The longest scenario_id and scenario_name the format allows, so a draft's -2 or (2) still fits
 * (SCENARIO_ID_MAX_LENGTH and SCENARIO_NAME_MAX_LENGTH in backend/src/ocmer/api/routes/scenarios.py).
 */
const SCENARIO_ID_MAX_LENGTH = 93
const SCENARIO_NAME_MAX_LENGTH = 150

/** An AI catalog template, as data/ai/approved-templates.json has it. */
interface AiTemplate {
  template_id: string
  supported_goals?: string[]
  scenario: unknown
}

const AI_TEMPLATES = aiCatalogFile.templates as AiTemplate[]

/**
 * The scenario format as GET /api/scenarios/schema answers it: the file, with TARGET_TEMPLATES as
 * target_template's allowed values, and the default when there's only one, as the backend lists them
 * (_with_target_templates in backend/src/ocmer/api/routes/scenarios.py). A new copy each time.
 */
function servedSchema(): ScenarioSchema {
  const schema = structuredClone(SCENARIO_SCHEMA)
  const field = schema.properties?.target_template
  if (field) {
    field.enum = [...TARGET_TEMPLATES].sort()
    if (TARGET_TEMPLATES.length === 1) field.default = TARGET_TEMPLATES[0]
  }
  return schema
}

/**
 * The example scenarios as GET /api/scenarios/examples answers them: the example files by file name,
 * then the AI catalog's templates in its order, each only if saving would take it, as the backend
 * leaves out one that doesn't pass (backend/src/ocmer/services/example_scenarios.py).
 */
function mockExamples(): ExampleScenario[] {
  const files = Object.entries(exampleFiles)
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([path, scenario]) => ({
      example_id: path.replace(/^.*\//, '').replace(/\.json$/, ''),
      source: 'example_file' as const,
      scenario,
    }))
  const templates = AI_TEMPLATES.map((template) => ({
    example_id: template.template_id,
    source: 'ai_template' as const,
    scenario: template.scenario,
    supported_goals: template.supported_goals ?? [],
  }))
  return structuredClone(
    [...files, ...templates].filter((example) => savingTakes(example.scenario)),
  ) as ExampleScenario[]
}

/** Whether saving would take a scenario: the format's rules, test case IDs that differ, and a template the backend has. */
function savingTakes(scenario: unknown): boolean {
  if (typeof scenario !== 'object' || scenario === null || Array.isArray(scenario)) return false
  const fields = scenario as Record<string, unknown>
  return (
    checkValue(SCENARIO_SCHEMA, fields).length === 0 &&
    repeatedTestCaseIds(fields).size === 0 &&
    TARGET_TEMPLATES.includes(String(fields.target_template))
  )
}

/**
 * Answer one API request from the fixtures. Called by request() in client.ts in place of fetch,
 * with the same method, path and body it would have sent to the backend.
 *
 * Resolves with a copy of the matching fixture, or for a kill, a new run or a decision with a built
 * response. Rejects with ApiError 404 when no fixture matches the path, as the backend does for an
 * unknown run, range or scenario, with the errors described in mockKill, mockStartRun and
 * mockDecide, and with 502 for a range in UNREACHABLE_RANGES.
 */
export async function mockRequest(method: string, path: string, body?: unknown): Promise<unknown> {
  await new Promise((resolve) => setTimeout(resolve, DELAY_MS))

  // A kill, a new run and a decision are the only requests that aren't answered from a file.
  const killMatch = path.match(/^\/api\/runs\/([^/]+)\/kill$/)
  if (method === 'POST' && killMatch?.[1]) {
    return mockKill(decodeURIComponent(killMatch[1]), body)
  }
  const startMatch = path.match(/^\/api\/scenarios\/([^/]+)\/runs$/)
  if (method === 'POST' && startMatch?.[1]) {
    return mockStartRun(decodeURIComponent(startMatch[1]), body)
  }
  const compareMatch = path.match(/^\/api\/scenarios\/([^/]+)\/runs\/compare$/)
  if (method === 'POST' && compareMatch?.[1]) {
    return mockRunsToCompare(decodeURIComponent(compareMatch[1]), body)
  }
  const decideMatch = path.match(/^\/api\/scenarios\/([^/]+)\/(approve|reject)$/)
  if (method === 'POST' && decideMatch?.[1]) {
    const decision = decideMatch[2] === 'approve' ? 'approved' : 'rejected'
    return mockDecide(decodeURIComponent(decideMatch[1]), decision, body)
  }
  const trialMatch = path.match(/^\/api\/scenarios\/([^/]+)\/trial$/)
  if (method === 'POST' && trialMatch?.[1]) {
    return mockTrial(decodeURIComponent(trialMatch[1]))
  }

  const rangeId = path.match(/^\/api\/ranges\/([^/]+)$/)?.[1]
  if (rangeId && UNREACHABLE_RANGES.has(decodeURIComponent(rangeId))) {
    throw new ApiError(502, RANGES_UNAVAILABLE)
  }

  // The scenario list's ?approval_status= is the only query string the API takes, so split it off
  // before the path is matched to a fixture file.
  const [pathname = path, query = ''] = path.split('?')
  if (method === 'GET' && pathname === '/api/scenarios') {
    return mockScenarioList(new URLSearchParams(query).get('approval_status'))
  }
  if (method === 'GET' && pathname === '/api/scenarios/schema') {
    return servedSchema()
  }
  if (method === 'GET' && pathname === '/api/scenarios/examples') {
    return mockExamples()
  }
  if (method === 'POST' && pathname === '/api/scenarios') {
    return mockSave(body)
  }
  if (method === 'POST' && pathname === '/api/scenarios/drafts') {
    return mockDraft(body)
  }

  // Map the API path to its fixture file: drop the "/api/" prefix and add ".json", so
  // "/api/runs/run-0001/events" becomes "../mocks/fixtures/runs/run-0001/events.json".
  const fixture = fixtures[`../mocks/fixtures/${pathname.replace(/^\/api\//, '')}.json`]
  if (method !== 'GET' || fixture === undefined) {
    // No fixture for this run, range or scenario ID (or path): answer like the backend's "not found".
    const runId = pathname.match(/^\/api\/runs\/([^/]+)/)?.[1]
    if (runId) throw new ApiError(404, `Run ${decodeURIComponent(runId)} not found`)
    if (rangeId) throw new ApiError(404, `Range ${decodeURIComponent(rangeId)} not found`)
    const scenarioId = pathname.match(/^\/api\/scenarios\/([^/]+)$/)?.[1]
    if (scenarioId) throw new ApiError(404, `Scenario ${decodeURIComponent(scenarioId)} not found`)
    throw new ApiError(404, 'Not Found')
  }
  // Return a copy so a caller that changes the data can't change the shared fixture for the
  // next request.
  return structuredClone(fixture)
}

/** The statuses GET /api/scenarios can filter by, in the order FastAPI's 422 message lists them. */
const APPROVAL_STATUSES: readonly ApprovalStatus[] = ['pending_approval', 'approved', 'rejected']

/**
 * Answer GET /api/scenarios from scenarios.json, keeping only the scenarios with the requested
 * approval status when there is one. An unknown status gets the backend's 422.
 */
function mockScenarioList(approvalStatus: string | null): ScenarioSummary[] {
  const scenarios = structuredClone(fixtures['../mocks/fixtures/scenarios.json'] as ScenarioSummary[])
  if (approvalStatus === null) return scenarios
  if (!APPROVAL_STATUSES.includes(approvalStatus as ApprovalStatus)) {
    throw new ApiError(422, "Input should be 'pending_approval', 'approved' or 'rejected'")
  }
  return scenarios.filter((scenario) => scenario.approval_status === approvalStatus)
}

/**
 * Answer a request to run a scenario (POST /api/scenarios/{scenario_id}/runs) from the scenario's
 * fixture, checking in the same order as the backend, so the same request gets the same error in
 * both modes:
 *
 * 1. 404 when there is no fixture for the scenario ID.
 * 2. 409 when the scenario is waiting for approval or rejected: only approved scenarios can be run.
 * 3. 503 for a scenario in RUN_UNAVAILABLE_SCENARIOS, as the backend answers when it can't reach
 *    its database. Nothing is created.
 * 4. 422 when the body gives settings a run can't have (see checkRunSettings, 5.8.3).
 * 5. Otherwise the new run's summary. Like the backend, the mock creates the run as pending
 *    (addRun), with the target template, profile and replicas the body gives in place of the
 *    scenario's, so its page opens and it shows in the runs list. Nothing carries a mock run out, so
 *    it stays pending until it is killed or the page is reloaded.
 */
function mockStartRun(scenarioId: string, body: unknown): RunSummary {
  const scenario = runnableScenario(scenarioId)
  const settings = body === undefined ? {} : checkRunSettings(body)
  return addRun(scenario, settings)
}

/**
 * Answer a request to run a scenario with each of several settings, to compare the runs
 * (POST /api/scenarios/{scenario_id}/runs/compare, 5.8.4), checking as mockStartRun does, and then,
 * as the backend does, 422 for fewer than 2 or more than 4 settings, or two that give the same
 * environment: the same target template, profile (default is baseline) and replicas. Nothing is
 * created unless every run can be: then each is added, pending, in order.
 */
function mockRunsToCompare(scenarioId: string, body: unknown): RunsToCompare {
  const scenario = runnableScenario(scenarioId)
  const given = typeof body === 'object' && body !== null ? (body as { settings?: unknown }).settings : undefined
  if (!Array.isArray(given) || given.length < 2 || given.length > MAX_SETTINGS) {
    throw new ApiError(422, `settings: Give 2 to ${MAX_SETTINGS} settings to compare`)
  }
  const resolved = given.map((entry) => resolveSettings(scenario, checkRunSettings(entry)))
  const seen = new Map<string, number>()
  resolved.forEach((entry, index) => {
    const key = settingsKey(entry)
    const first = seen.get(key)
    if (first !== undefined) {
      const targets = entry.replicas === 1 ? 'target' : 'targets'
      throw new ApiError(
        422,
        `Settings ${first + 1} and ${index + 1} give the same environment (${entry.target_template}, the ` +
          `${entry.profile} profile with ${entry.replicas} ${targets}), so nothing was run. Choose settings that differ.`,
      )
    }
    seen.set(key, index)
  })
  return { runs: resolved.map((entry) => addRun(scenario, entry)) }
}

/**
 * The saved scenario a run can start from, checking in the same order as the backend: 404 when there
 * is no fixture for the scenario ID, 409 when it is waiting for approval or rejected, and 503 for a
 * scenario in RUN_UNAVAILABLE_SCENARIOS, as the backend answers when it can't reach its database.
 */
function runnableScenario(scenarioId: string): Scenario {
  const saved = fixtures[`../mocks/fixtures/scenarios/${scenarioId}.json`] as SavedScenarioDetail | undefined
  // approval-counts.json is in the same folder, but it isn't a scenario.
  if (!saved?.scenario || !saved.approval) {
    throw new ApiError(404, `Scenario ${scenarioId} not found`)
  }
  const approval = saved.approval.approval_status
  if (approval !== 'approved') {
    const state = approval === 'pending_approval' ? 'waiting for approval' : approval
    throw new ApiError(409, `Scenario ${scenarioId} is ${state}; only approved scenarios can be run`)
  }
  if (RUN_UNAVAILABLE_SCENARIOS.has(scenarioId)) {
    throw new ApiError(503, DATABASE_UNAVAILABLE)
  }
  return saved.scenario
}

/** The profiles a run can be given, in the order the backend's 422 message lists them. */
const PROFILES: readonly Profile[] = ['baseline', 'default', 'lab']

/**
 * A run's settings as the backend's RunSettings checks them (5.8.3): an object with only
 * target_template (one of TARGET_TEMPLATES, 1.8.1), profile (baseline, default or lab) and replicas (a
 * whole number, 1 to 5), any of which can be null or left out. Anything else is the backend's 422.
 */
function checkRunSettings(body: unknown): RunSettings {
  if (typeof body !== 'object' || body === null || Array.isArray(body)) {
    throw new ApiError(422, 'body: Input should be a valid dictionary or object to extract fields from')
  }
  const { target_template, profile, replicas, ...others } = body as Record<string, unknown>
  const extra = Object.keys(others)[0]
  if (extra !== undefined) throw new ApiError(422, `body.${extra}: Extra inputs are not permitted`)
  if (target_template !== undefined && target_template !== null) {
    if (typeof target_template !== 'string') {
      throw new ApiError(422, 'body.target_template: Input should be a valid string')
    }
    if (!TARGET_TEMPLATES.includes(target_template)) {
      throw new ApiError(
        422,
        `body.target_template: Unknown target template '${target_template}'; expected one of: ` +
          [...TARGET_TEMPLATES].sort().join(', '),
      )
    }
  }
  if (profile !== undefined && profile !== null && !PROFILES.includes(profile as Profile)) {
    throw new ApiError(422, "body.profile: Input should be 'baseline', 'default' or 'lab'")
  }
  const wholeReplicas = typeof replicas === 'number' && Number.isInteger(replicas)
  if (replicas !== undefined && replicas !== null && !(wholeReplicas && replicas >= 1 && replicas <= 5)) {
    throw new ApiError(422, 'body.replicas: Input should be a whole number from 1 to 5')
  }
  return {
    target_template: (target_template as string | null | undefined) ?? null,
    profile: (profile as Profile | null | undefined) ?? null,
    replicas: (replicas as number | null | undefined) ?? null,
  }
}

/**
 * The target template, profile and replicas a run of the scenario starts with: these settings, or else
 * the scenario's own.
 */
function resolveSettings(scenario: Scenario, settings: RunSettings): ChosenSettings {
  const own = settingsOf(scenario)
  return {
    target_template: settings.target_template ?? own.target_template,
    profile: settings.profile ?? (scenario.environment_config.profile as Profile | undefined) ?? own.profile,
    replicas: settings.replicas ?? own.replicas,
  }
}

/**
 * Add a pending run of a scenario to the fixtures, in memory, as the backend creates one: the next
 * run ID, the target template its targets are built from (the scenario's, unless the settings give
 * another, 1.8.1), the scenario's settings with the profile and replicas it runs with (as the backend
 * records them, 4.5.1), and every test case waiting. It goes first in the runs list, which is newest
 * first, and the scenario's run count goes up. Reloading the page undoes this.
 */
function addRun(scenario: Scenario, settings: RunSettings = {}): RunSummary {
  const { target_template, profile, replicas } = resolveSettings(scenario, settings)
  const runs = fixtures['../mocks/fixtures/runs.json'] as RunSummary[]
  // The fixtures' run IDs are numbered, so the new run takes the next number.
  const lastNumber = Math.max(0, ...runs.map((entry) => Number(entry.run_id.replace(/^run-/, '')) || 0))
  const summary: RunSummary = {
    run_id: `run-${String(lastNumber + 1).padStart(4, '0')}`,
    scenario_id: scenario.scenario_id,
    scenario_name: scenario.scenario_name,
    target_template,
    status: 'pending',
    started_at: null,
    ended_at: null,
    duration_seconds: null,
  }
  const run: RunDetail = {
    ...summary,
    environment_config: { ...scenario.environment_config, profile, replicas: String(replicas) },
    peak_cpu_percent: null,
    peak_memory_mb: null,
    cleanup_status: null,
    cleanup_error: null,
    killed_by: null,
    killed_at: null,
    kill_reason: null,
    error_reason: null,
    // The test cases as a run copies them: waiting, with no steps' results yet (2.6.4).
    test_cases: scenario.test_cases.map((testCase) => ({
      test_case_id: testCase.test_case_id,
      action: testCase.action,
      expected_outcome: testCase.expected_outcome,
      actual_outcome: null,
      result: 'pending',
      duration_seconds: null,
      steps: null,
    })),
  }
  fixtures[`../mocks/fixtures/runs/${summary.run_id}.json`] = run
  fixtures[`../mocks/fixtures/runs/${summary.run_id}/events.json`] = []
  runs.unshift(summary)

  const listed = (fixtures['../mocks/fixtures/scenarios.json'] as ScenarioSummary[]).find(
    (entry) => entry.scenario_id === scenario.scenario_id,
  )
  if (listed) listed.run_count += 1
  // A copy, so a caller that changes it can't change the runs list's entry.
  return structuredClone(summary)
}

/**
 * Answer a request to save a scenario (POST /api/scenarios), checking in the same order as the
 * backend, so the same scenario gets the same answer in both modes:
 *
 * 1. 503 for a scenario_id in SAVE_UNAVAILABLE_IDS, as the backend answers when it can't reach its
 *    database, which it opens before it reads the scenario. Nothing is saved.
 * 2. 422 when the body isn't a JSON object.
 * 3. 422 for the scenario format's rules, checked by the New scenario form's own checks
 *    (utils/scenarioFormat.ts), and for test cases that share an ID, as the backend's validator does.
 *    The paths and types are the backend's; the format's messages are the form's.
 * 4. 422 for a target template the backend doesn't have (see TARGET_TEMPLATES).
 * 5. 422 for an ID that names a page (see RESERVED_SCENARIO_IDS).
 * 6. 409 when another scenario has the name, or a scenario has the ID.
 * 7. Otherwise the saved scenario, approved. Like the backend, the mock keeps it (addScenario), so it
 *    shows in the Scenarios list and the System page's counts, its page opens, and Run works on it.
 */
function mockSave(body: unknown): SavedScenario {
  const fields = typeof body === 'object' && body !== null && !Array.isArray(body) ? (body as Record<string, unknown>) : null
  if (fields && SAVE_UNAVAILABLE_IDS.has(String(fields.scenario_id))) {
    throw new ApiError(503, DATABASE_UNAVAILABLE)
  }
  if (!fields) {
    throw scenarioInvalid([{ path: '<root>', message: 'Scenario must be a JSON object.', type: 'model_type' }])
  }
  const problems = checkValue(SCENARIO_SCHEMA, fields)
  const repeated = [...repeatedTestCaseIds(fields).keys()]
  if (repeated.length > 0) {
    problems.push({
      path: 'test_cases',
      message: `Value error, Duplicate test_case_id: ${repeated.join(', ')}. Each test case needs a unique ID.`,
      type: 'value_error',
    })
  }
  if (problems.length > 0) throw scenarioInvalid(problems)

  const scenario = fields as unknown as Scenario
  if (!TARGET_TEMPLATES.includes(scenario.target_template)) {
    throw scenarioInvalid([
      {
        path: 'target_template',
        message: `Unknown target_template '${scenario.target_template}'; expected one of: ${TARGET_TEMPLATES.join(', ')}.`,
        type: 'unknown_target_template',
      },
    ])
  }
  if (RESERVED_SCENARIO_IDS.has(scenario.scenario_id.toLowerCase())) {
    throw scenarioInvalid([
      {
        path: 'scenario_id',
        message: `'${scenario.scenario_id}' is the name of a page, so a scenario with this ID couldn't be opened. Choose another ID.`,
        type: 'reserved_scenario_id',
      },
    ])
  }
  const listed = fixtures['../mocks/fixtures/scenarios.json'] as ScenarioSummary[]
  const named = listed.find(
    (entry) => entry.scenario_name === scenario.scenario_name && entry.scenario_id !== scenario.scenario_id,
  )
  if (named) {
    throw new ApiError(409, `Scenario name '${scenario.scenario_name}' is already used by '${named.scenario_id}'`)
  }
  if (listed.some((entry) => entry.scenario_id === scenario.scenario_id)) {
    throw new ApiError(409, `Scenario '${scenario.scenario_id}' is already saved`)
  }
  return addScenario(scenario)
}

/** The backend's 422 for an invalid scenario: every problem on one line, and each with its field. */
function scenarioInvalid(problems: FieldError[]): ApiError {
  const summary = problems.map((problem) => `${problem.path}: ${problem.message}`).join('; ')
  return new ApiError(422, `Scenario validation failed (${problems.length} error(s)): ${summary}`, problems)
}

/**
 * Add a saved scenario to the fixtures, in memory, as the backend saves one: approved (or, for an AI
 * draft, waiting for approval, with where it came from), with nobody's decision, last in the Scenarios
 * list (which is oldest first), with no runs, and counted on the System page. Reloading the page undoes this.
 */
function addScenario(
  scenario: Scenario,
  approval_status: 'approved' | 'pending_approval' = 'approved',
  ai: DraftOriginInfo | null = null,
): SavedScenario {
  const { scenario_id, scenario_name, target_template } = scenario
  const saved: SavedScenarioDetail = {
    // As the backend reads it back: an optional field that wasn't sent is null.
    scenario: {
      ...structuredClone(scenario),
      description: scenario.description ?? null,
      vulnerability: { ...scenario.vulnerability, id: scenario.vulnerability.id ?? null },
    },
    approval: { scenario_id, approval_status, decided_by: null, decided_at: null, reason: null },
    ai,
  }
  fixtures[`../mocks/fixtures/scenarios/${scenario_id}.json`] = saved
  ;(fixtures['../mocks/fixtures/scenarios.json'] as ScenarioSummary[]).push({
    scenario_id,
    scenario_name,
    target_template,
    approval_status,
    run_count: 0,
  })
  ;(fixtures['../mocks/fixtures/scenarios/approval-counts.json'] as ApprovalCounts)[approval_status] += 1
  return { scenario_id, scenario_name, approval_status }
}

/**
 * Answer a request to draft a scenario with AI (POST /api/scenarios/drafts) as the backend does, with
 * the AI standing in for itself. Checked in the backend's order:
 *
 * 1. 422 when the body isn't {"goal": ..., "mode": ...} with 1 to 1,000 characters that aren't all
 *    spaces and a mode of template (the default) or write, as the backend's request model refuses it
 *    before the AI is asked.
 * 2. With mode "template": 422 with the AI planner's message when no template supports the goal. (The
 *    real planner reads the goal's meaning, so other wording can work there; mock mode takes only a
 *    template's own goals.) Otherwise the draft is the template's scenario.
 * 3. With mode "write" (3.7): 422 with the AI's reason for a goal about SSH, which the target can't check.
 *    Otherwise the draft is WRITTEN_DRAFT, whatever the goal, with its review flags.
 * 4. The draft is saved in memory waiting for approval, with where it came from (addScenario), under the
 *    first ID and name no saved scenario has, with -2 or (2) and so on added, as the backend saves a draft.
 *
 * Takes DRAFT_DELAY_MS longer than other requests, as drafting does.
 */
async function mockDraft(body: unknown): Promise<SavedDraft> {
  const { goal, mode } = draftRequest(body)
  const wanted = goal.trim().toLowerCase()
  const template =
    mode === 'template'
      ? AI_TEMPLATES.find((candidate) =>
          (candidate.supported_goals ?? []).some((supported) => supported.trim().toLowerCase() === wanted),
        )
      : undefined
  await new Promise((resolve) => setTimeout(resolve, DRAFT_DELAY_MS))
  if (mode === 'template' && (!template || !savingTakes(template.scenario))) throw new ApiError(422, UNSUPPORTED_GOAL)
  if (mode === 'write' && wanted.includes('ssh')) throw new ApiError(422, REFUSED_WRITE)

  const draft = structuredClone(template ? template.scenario : WRITTEN_DRAFT) as Scenario
  const listed = fixtures['../mocks/fixtures/scenarios.json'] as ScenarioSummary[]
  const ids = new Set(listed.map((entry) => entry.scenario_id))
  const names = new Set(listed.map((entry) => entry.scenario_name))
  draft.scenario_id = firstFree(
    draft.scenario_id,
    (value) => ids.has(value) || RESERVED_SCENARIO_IDS.has(value.toLowerCase()),
    (number) => `-${number}`,
    SCENARIO_ID_MAX_LENGTH,
  )
  draft.scenario_name = firstFree(draft.scenario_name, (value) => names.has(value), (number) => ` (${number})`, SCENARIO_NAME_MAX_LENGTH)
  const status = fixtures['../mocks/fixtures/ollama/status.json'] as { model?: string } | undefined
  const model = status?.model ?? 'llama3.2:3b'
  const template_id = template?.template_id ?? null
  const flags = template ? [] : WRITTEN_DRAFT_FLAGS.map((flag) => ({ ...flag }))
  const saved = addScenario(draft, 'pending_approval', { mode, goal, model, template_id, flags })
  return { ...saved, mode, template_id, model }
}

/** The goal and mode in a draft request, or the backend's 422 for a body its request model refuses. */
function draftRequest(body: unknown): { goal: string; mode: DraftMode } {
  const fields = typeof body === 'object' && body !== null && !Array.isArray(body) ? (body as Record<string, unknown>) : null
  if (!fields) throw new ApiError(422, 'Input should be a valid dictionary or object to extract fields from')
  const extra = Object.keys(fields).filter((name) => name !== 'goal' && name !== 'mode')
  if (extra.length > 0) throw new ApiError(422, extra.map(() => 'Extra inputs are not permitted').join('; '))
  const { goal, mode = 'template' } = fields
  if (goal === undefined) throw new ApiError(422, 'Field required')
  if (typeof goal !== 'string') throw new ApiError(422, 'Input should be a valid string')
  if (goal.length < 1) throw new ApiError(422, 'String should have at least 1 character')
  if (goal.length > 1000) throw new ApiError(422, 'String should have at most 1000 characters')
  if (!goal.trim()) throw new ApiError(422, 'Value error, Enter a goal containing more than whitespace.')
  if (mode !== 'template' && mode !== 'write') throw new ApiError(422, "Input should be 'template' or 'write'")
  return { goal: goal.trim(), mode }
}

/**
 * Answer a request to try a draft (POST /api/scenarios/{scenario_id}/trial, 3.7) as the backend does,
 * with every step passing:
 *
 * 1. 404 when there is no fixture for the scenario ID.
 * 2. 409 when it isn't waiting for approval.
 * 3. Otherwise each test case with steps passes, with what a run would show for it, and one without any
 *    isn't run. Nothing is saved. Takes TRIAL_DELAY_MS longer than other requests, as a trial does.
 */
async function mockTrial(scenarioId: string): Promise<ScenarioTrial> {
  const saved = fixtures[`../mocks/fixtures/scenarios/${scenarioId}.json`] as SavedScenarioDetail | undefined
  if (!saved?.scenario || !saved.approval) throw new ApiError(404, `Scenario ${scenarioId} not found`)
  const status = saved.approval.approval_status
  if (status !== 'pending_approval') {
    throw new ApiError(409, `Scenario ${scenarioId} is ${status}; only a draft waiting for approval can be tried`)
  }
  await new Promise((resolve) => setTimeout(resolve, TRIAL_DELAY_MS))
  const range_id = 'trial-mock'
  const containerFor = (runIn: string | undefined) => (runIn === 'tool' ? `${range_id}-tool-1` : `${range_id}-linux-target-1`)
  const test_cases = saved.scenario.test_cases.map(({ test_case_id, action, expected_outcome, steps = [] }) => ({
    test_case_id,
    action,
    expected_outcome,
    result: steps.length > 0 ? ('pass' as const) : ('not_run' as const),
    actual_outcome:
      steps.length > 0
        ? steps
            .map(
              (step, index) =>
                `Step ${index + 1} of ${steps.length}, in ${step.run_in === 'tool' ? `the tool container ${containerFor(step.run_in)}` : `target ${containerFor(step.run_in)}`}: ${step.command}\nPassed: ended with exit code ${step.expected_exit_code}, as expected (0.1 s).`,
            )
            .join('\n\n')
        : "No steps, so it wasn't run.",
    duration_seconds: steps.length > 0 ? 0.1 * steps.length : null,
    // Each step's result, as the backend answers them (2.6.4): an empty list for a test case with no steps.
    steps: steps.map(
      (step, index): StepResult => ({
        number: index + 1,
        command: step.command,
        run_in: step.run_in === 'tool' ? 'tool' : 'target',
        result: 'pass',
        container: containerFor(step.run_in),
        exit_code: step.expected_exit_code,
        duration_seconds: 0.1,
        summary: `Passed: ended with exit code ${step.expected_exit_code}, as expected (0.1 s).`,
        output: null,
        errors: null,
      }),
    ),
  }))
  return {
    scenario_id: scenarioId,
    range_id,
    passed: test_cases.every((testCase) => testCase.result === 'pass'),
    test_cases,
    error: null,
    cleanup_status: 'verified',
    cleanup_error: null,
  }
}

/** value if it isn't taken, or else value with the first free ending, shortened so it fits maxLength (as _first_free in the backend). */
function firstFree(value: string, taken: (value: string) => boolean, ending: (n: number) => string, maxLength: number): string {
  if (!taken(value)) return value
  for (let number = 2; ; number += 1) {
    const end = ending(number)
    const candidate = value.slice(0, maxLength - end.length) + end
    if (!taken(candidate)) return candidate
  }
}

/** A decision on a scenario, named as its approval_status is once the decision is made. */
type Decision = 'approved' | 'rejected'

/**
 * Answer a request to approve or reject a scenario (POST /api/scenarios/{scenario_id}/approve or
 * /reject) from the scenario's fixture, checking in the same order as the backend, so the same
 * request gets the same answer in both modes:
 *
 * 1. 422 when the request body is invalid (see validateDecisionRequest). As for a kill, the
 *    backend's framework checks the body before the endpoint's code runs, so this comes first.
 * 2. 404 when there is no fixture for the scenario ID.
 * 3. 503 for a scenario in DECISION_UNAVAILABLE_SCENARIOS, as the backend answers when it can't
 *    reach its database. Nothing is recorded.
 * 4. The scenario's decision as it is, when it was already decided the same way: asking again
 *    changes nothing.
 * 5. 409 when it was decided the other way, since a decision is final.
 * 6. Otherwise the new decision, which the mock records (recordDecision), so the scenario's page
 *    shows it and, once the scenario is approved, Run works on it.
 */
function mockDecide(scenarioId: string, decision: Decision, body: unknown): PlanDecision {
  const problems = validateDecisionRequest(decision, body)
  if (problems.length > 0) {
    // client.ts joins FastAPI's per-field messages with "; ", so do the same here.
    throw new ApiError(422, problems.join('; '))
  }
  const saved = fixtures[`../mocks/fixtures/scenarios/${scenarioId}.json`] as SavedScenarioDetail | undefined
  // approval-counts.json is in the same folder, but it isn't a scenario.
  if (!saved?.scenario || !saved.approval) {
    throw new ApiError(404, `Scenario ${scenarioId} not found`)
  }
  if (DECISION_UNAVAILABLE_SCENARIOS.has(scenarioId)) {
    throw new ApiError(503, DATABASE_UNAVAILABLE)
  }
  const current = saved.approval.approval_status
  if (current === decision) return structuredClone(saved.approval)
  if (current !== 'pending_approval') {
    throw new ApiError(
      409,
      `Scenario ${scenarioId} is ${current}; only a scenario waiting for approval can be ${decision}`,
    )
  }
  const request = (body ?? {}) as ApproveRequest
  recordDecision(saved, {
    scenario_id: scenarioId,
    approval_status: decision,
    // Like the backend: spaces at either end removed, and "operator" when no name is given.
    decided_by: request.decided_by?.trim() ?? 'operator',
    decided_at: isoSeconds(new Date()),
    reason: request.reason?.trim() ?? null,
  })
  return structuredClone(saved.approval)
}

/**
 * Record a decision on a scenario's fixture, in memory, as the backend would: the scenario's
 * approval, its entry in the Scenarios list and the System page's counts all change. Reloading the
 * page undoes this.
 */
function recordDecision(saved: SavedScenarioDetail, decision: PlanDecision): void {
  const before = saved.approval.approval_status
  saved.approval = decision

  const listed = (fixtures['../mocks/fixtures/scenarios.json'] as ScenarioSummary[]).find(
    (entry) => entry.scenario_id === decision.scenario_id,
  )
  if (listed) listed.approval_status = decision.approval_status

  const counts = fixtures['../mocks/fixtures/scenarios/approval-counts.json'] as ApprovalCounts
  counts[before] -= 1
  counts[decision.approval_status] += 1
}

/** A time in the fixtures' format, to the second, e.g. "2026-10-05T15:01:35Z". */
function isoSeconds(time: Date): string {
  return time.toISOString().replace(/\.\d{3}Z$/, 'Z')
}

/**
 * Answer a kill request (POST /api/runs/{run_id}/kill) using the run's fixture, checking in the
 * same order as the backend, so the same request gets the same error in both modes:
 *
 * 1. 422 when the request body is invalid (see validateKillRequest). The backend's framework
 *    (FastAPI) validates the body before the endpoint's code runs, so this comes first even
 *    for an unknown or finished run.
 * 2. 404 when there is no fixture for the run ID.
 * 3. 409 when the run is not active: only pending or running runs can be killed.
 * 4. 502 for a run in KILL_UNAVAILABLE_RUNS, as the backend answers when it can't reach the run's
 *    environment. Nothing is recorded, so the run stays active.
 * 5. Otherwise a kill response that records who killed the run, when and why, with status
 *    killed. Like the backend once it has torn the environment down, the mock marks the run
 *    killed (markKilled), so fetching the run again shows it killed.
 */
function mockKill(runId: string, body: unknown): KillResponse {
  const problems = validateKillRequest(body)
  if (problems.length > 0) {
    // client.ts joins FastAPI's per-field messages with "; ", so do the same here.
    throw new ApiError(422, problems.join('; '))
  }
  const request = body as KillRequest

  const run = fixtures[`../mocks/fixtures/runs/${runId}.json`] as RunDetail | undefined
  if (!run) {
    throw new ApiError(404, `Run ${runId} not found`)
  }
  if (run.status !== 'pending' && run.status !== 'running') {
    throw new ApiError(409, `Run ${runId} is ${run.status}; only pending or running runs can be killed`)
  }
  if (KILL_UNAVAILABLE_RUNS.has(runId)) {
    throw new ApiError(502, KILL_UNAVAILABLE)
  }
  const response: KillResponse = {
    run_id: runId,
    status: 'killed',
    // The backend defaults requested_by to "operator" until the system has user accounts.
    killed_by: request.requested_by?.trim() ?? 'operator',
    killed_at: killTime(run),
    kill_reason: request.reason.trim(),
  }
  markKilled(run, response)
  return response
}

/**
 * When the mock records a kill. The fixtures' runs all happened on one day in the past, so a
 * running run is treated as killed at the moment its fixture describes (its start time plus its
 * duration so far), keeping its start time, end time and duration consistent. A pending run has
 * no timeline yet, so it uses the current time.
 */
function killTime(run: RunDetail): string {
  if (run.started_at === null || run.duration_seconds === null) return new Date().toISOString()
  return isoSeconds(new Date(Date.parse(run.started_at) + run.duration_seconds * 1000))
}

/**
 * Change a run's fixture, in memory, to how the backend shows a killed run once the Testing
 * Center has stopped it: status killed with the kill record, an end time, test cases that hadn't
 * run marked not_run, and the cleanup check passed. The runs list entry is updated to match, and
 * the run's range is gone, since the kill tore it down. Reloading the page reloads the fixture
 * files and undoes this.
 */
function markKilled(run: RunDetail, kill: KillResponse): void {
  run.status = 'killed'
  run.killed_by = kill.killed_by
  run.killed_at = kill.killed_at
  run.kill_reason = kill.kill_reason
  run.ended_at = kill.killed_at
  run.cleanup_status = 'verified'
  run.cleanup_error = null
  for (const testCase of run.test_cases) {
    if (testCase.result === 'pending') testCase.result = 'not_run'
  }

  const summary = (fixtures['../mocks/fixtures/runs.json'] as RunSummary[]).find(
    (entry) => entry.run_id === run.run_id,
  )
  if (summary) {
    summary.status = run.status
    summary.ended_at = run.ended_at
    summary.duration_seconds = run.duration_seconds
  }

  const ranges = fixtures['../mocks/fixtures/ranges.json'] as RangeSummary[]
  const rangeIndex = ranges.findIndex((entry) => entry.range_id === run.run_id)
  if (rangeIndex !== -1) ranges.splice(rangeIndex, 1)
  delete fixtures[`../mocks/fixtures/ranges/${run.run_id}.json`]
}

/**
 * Check a kill request body against the same rules as the backend's KillRequest schema
 * (backend/src/ocmer/api/schemas/runs.py), returning one message per problem in FastAPI's
 * wording, or an empty array when the body is valid:
 *
 * - reason: required string, 1 to 500 characters once spaces at either end are removed, as in
 *   the backend, so a reason of only spaces is rejected.
 * - requested_by: optional string, 1 to 100 characters when given; the backend uses "operator"
 *   when it is omitted.
 */
function validateKillRequest(body: unknown): string[] {
  if (typeof body !== 'object' || body === null) {
    return ['Field required']
  }
  const { reason, requested_by } = body as Record<string, unknown>
  return [
    checkString(reason, { required: true, maxLength: 500 }),
    checkString(requested_by, { required: false, maxLength: 100 }),
  ].filter((problem): problem is string => problem !== undefined)
}

/**
 * Check an approve or reject request body against the same rules as the backend's ApproveRequest
 * and RejectRequest schemas (backend/src/ocmer/api/schemas/saved_scenarios.py), returning one
 * message per problem in FastAPI's wording, or an empty array when the body is valid:
 *
 * - decided_by: optional string, 1 to 100 characters when given, counted as for a kill; the
 *   backend uses "operator" when it's left out.
 * - reason: required to reject. To approve, an optional note, which can also be null. 1 to 500
 *   characters when given.
 *
 * An approval's body is optional, so no body at all is valid there; a rejection needs one.
 */
function validateDecisionRequest(decision: Decision, body: unknown): string[] {
  if (decision === 'approved' && (body === undefined || body === null)) return []
  if (typeof body !== 'object' || body === null) {
    return ['Field required']
  }
  const { decided_by, reason } = body as Record<string, unknown>
  const noNote = decision === 'approved' && reason === null
  return [
    checkString(decided_by, { required: false, maxLength: 100 }),
    noNote ? undefined : checkString(reason, { required: decision === 'rejected', maxLength: 500 }),
  ].filter((problem): problem is string => problem !== undefined)
}

/** One field's problem in FastAPI's wording, or undefined when the value is valid. */
function checkString(
  value: unknown,
  rules: { required: boolean; maxLength: number },
): string | undefined {
  if (value === undefined) return rules.required ? 'Field required' : undefined
  if (typeof value !== 'string') return 'Input should be a valid string'
  // Count characters the way the backend does: after removing spaces at either end, and by
  // code point, so an emoji counts as one.
  const length = [...value.trim()].length
  if (length < 1) return 'String should have at least 1 character'
  if (length > rules.maxLength) return `String should have at most ${rules.maxLength} characters`
  return undefined
}

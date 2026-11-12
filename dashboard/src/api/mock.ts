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
//   GET  /api/ollama/status           -> ollama/status.json
//
// The only state the mock keeps is kills: a successful kill marks the run killed and removes its
// range in memory (see markKilled), so the kill switch can be demonstrated. Reloading the page
// restores the fixture files' data. To change the sample data, edit the fixture files and follow the rules in
// src/mocks/fixtures/README.md.

import { ApiError } from './client'
import type {
  ApprovalStatus,
  KillRequest,
  KillResponse,
  RangeSummary,
  RunDetail,
  RunSummary,
  ScenarioSummary,
} from './types'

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
 * Answer one API request from the fixtures. Called by request() in client.ts in place of fetch,
 * with the same method, path and body it would have sent to the backend.
 *
 * Resolves with a copy of the matching fixture, or for a kill request with a built kill
 * response. Rejects with ApiError 404 when no fixture matches the path, as the backend does
 * for an unknown run or range, with the kill errors described in mockKill, and with 502 for a
 * range in UNREACHABLE_RANGES.
 */
export async function mockRequest(method: string, path: string, body?: unknown): Promise<unknown> {
  await new Promise((resolve) => setTimeout(resolve, DELAY_MS))

  // POST /api/runs/{run_id}/kill is the only request that isn't answered from a file.
  const killMatch = path.match(/^\/api\/runs\/([^/]+)\/kill$/)
  if (method === 'POST' && killMatch?.[1]) {
    return mockKill(decodeURIComponent(killMatch[1]), body)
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
  const killedAt = new Date(Date.parse(run.started_at) + run.duration_seconds * 1000)
  // Same format as the fixtures, e.g. "2026-10-05T15:01:35Z".
  return killedAt.toISOString().replace(/\.\d{3}Z$/, 'Z')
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

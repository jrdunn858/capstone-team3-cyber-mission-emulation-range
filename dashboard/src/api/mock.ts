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
//
// The mock is stateless: fixtures are never modified, so a killed run keeps its fixture status
// and every page load sees the same data. To change the sample data, edit the fixture files and
// follow the rules in src/mocks/fixtures/README.md.

import { ApiError } from './client'
import type { KillRequest, KillResponse, RunDetail } from './types'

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
 * Answer one API request from the fixtures. Called by request() in client.ts in place of fetch,
 * with the same method, path and body it would have sent to the backend.
 *
 * Resolves with a copy of the matching fixture, or for a kill request with a built kill
 * response. Rejects with ApiError 404 when no fixture matches the path, as the backend does
 * for an unknown run, and with the kill errors described in mockKill.
 */
export async function mockRequest(method: string, path: string, body?: unknown): Promise<unknown> {
  await new Promise((resolve) => setTimeout(resolve, DELAY_MS))

  // POST /api/runs/{run_id}/kill is the only request that isn't answered from a file.
  const killMatch = path.match(/^\/api\/runs\/([^/]+)\/kill$/)
  if (method === 'POST' && killMatch?.[1]) {
    return mockKill(decodeURIComponent(killMatch[1]), body)
  }

  // Map the API path to its fixture file: drop the "/api/" prefix and add ".json", so
  // "/api/runs/run-0001/events" becomes "../mocks/fixtures/runs/run-0001/events.json".
  const fixture = fixtures[`../mocks/fixtures/${path.replace(/^\/api\//, '')}.json`]
  if (method !== 'GET' || fixture === undefined) {
    // No fixture for this run ID (or path): answer like the backend's "run not found".
    const runId = path.match(/^\/api\/runs\/([^/]+)/)?.[1]
    throw new ApiError(404, runId ? `Run ${decodeURIComponent(runId)} not found` : 'Not Found')
  }
  // Return a copy so a caller that changes the data can't change the shared fixture for the
  // next request.
  return structuredClone(fixture)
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
 * 4. Otherwise a kill response that records who killed the run, when and why. The status is
 *    the run's current status (pending or running); a real run would change to killed a few
 *    seconds later, but the mock doesn't change the fixture, so fetching the run again still
 *    shows its original status.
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
  return {
    run_id: runId,
    status: run.status,
    // The backend defaults requested_by to "operator" until the system has user accounts.
    killed_by: request.requested_by ?? 'operator',
    killed_at: new Date().toISOString(),
    kill_reason: request.reason,
  }
}

/**
 * Check a kill request body against the same rules as the backend's KillRequest schema
 * (backend/src/ocmer/api/schemas/runs.py), returning one message per problem in FastAPI's
 * wording, or an empty array when the body is valid:
 *
 * - reason: required string, 1 to 500 characters. Spaces count, as in the backend, so a reason
 *   of only spaces is accepted.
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
  // Count characters the way the backend does (by code point, so an emoji counts as one).
  const length = [...value].length
  if (length < 1) return 'String should have at least 1 character'
  if (length > rules.maxLength) return `String should have at most ${rules.maxLength} characters`
  return undefined
}

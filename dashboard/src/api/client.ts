// API client for the dashboard (task 5.1.4).
//
// This module is the dashboard's only route to the backend API. The Pinia stores call the
// functions below; pages and components never call the API directly. Keeping every request in
// one place means the rest of the app doesn't deal with URLs, HTTP or JSON, and the data source
// can be swapped without changing any page or store.
//
//   Pages  ->  Pinia stores  ->  this client  ->  backend API (real mode)
//                                             ->  src/mocks/fixtures (mock mode)
//
// The endpoints and response shapes follow the dashboard API contract in
// docs/api/dashboard-api.md; the TypeScript versions of those shapes are in ./types.ts.
//
// Every function returns a Promise. It resolves with the response data, or rejects with an
// ApiError that has a message the UI can show.

import type {
  ApprovalCounts,
  ApprovalStatus,
  ApproveRequest,
  AttackerEvent,
  DraftMode,
  ExampleScenario,
  FieldError,
  KillRequest,
  KillResponse,
  OllamaStatus,
  PlanDecision,
  RangeDetail,
  RangeSummary,
  RejectRequest,
  RunDetail,
  RunSettings,
  RunsToCompare,
  RunSummary,
  SavedDraft,
  SavedScenario,
  SavedScenarioDetail,
  ScenarioSchema,
  ScenarioSummary,
  ScenarioTrial,
} from './types'

/**
 * True when requests are answered from the fixtures in src/mocks/fixtures instead of the backend.
 *
 * Set by VITE_API_MOCK in dashboard/.env.development (on for `npm run dev`) and
 * dashboard/.env.api (off for `npm run dev:api`). Only possible on the dev server: production
 * builds always call the real API, and the mock code and fixtures are left out of them.
 *
 * Used here to pick the data source, and by App.vue to show the "Mock data" tag in the menu bar.
 */
export const isMockMode = import.meta.env.DEV && import.meta.env.VITE_API_MOCK === 'true'

/**
 * Prefix added to every API path. Empty (the default) means requests go to the same server that
 * served the dashboard, which forwards /api to the backend: the Vite dev server's proxy in
 * development (see vite.config.ts) and nginx in the dashboard container (task 5.6.5). Set
 * VITE_API_BASE_URL only to call a backend on another host directly, which requires the backend
 * to allow cross-origin (CORS) requests.
 */
const API_BASE_URL = import.meta.env.VITE_API_BASE_URL ?? ''

/** What every page says when no answer came from the backend, and what to do about it. */
const NO_ANSWER = "OCMER's server (the backend) isn't answering. Start it with ./run-backend.ps1, then try again."

/**
 * The error every client function rejects with when a request fails.
 *
 * - status: the HTTP status code (for example 404 "run not found", 409 "run is not active",
 *   422 "invalid request", 502 "the run's environment couldn't be reached"), or 0 when the
 *   backend could not be reached or did not return valid JSON.
 * - detail: a message suitable for showing to the user. It is the backend's own error message
 *   when there is one.
 *
 * - errors: for the 422 an invalid scenario gets, each problem with its field, so the New scenario
 *   form (5.5.2) can show each one next to its field. Empty for every other error.
 * - noAnswer: true when no answer came from the backend at all: it couldn't be reached, or the proxy
 *   in front of it answered 502 to 504 for it. The status is then 0 or the proxy's, and says nothing
 *   about what the backend would have answered.
 *
 * Stores catch ApiError and keep detail in their error state for pages to display; a store can
 * also check status, for example to show a "Run not found" page on 404.
 */
export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly detail: string,
    readonly errors: FieldError[] = [],
    readonly noAnswer = false,
  ) {
    super(detail)
    this.name = 'ApiError'
  }
}

/**
 * Get a summary of every run, newest first (GET /api/runs).
 *
 * Used by the runs store's fetchRuns action (task 5.2.2) to fill the runs list page (5.2.3),
 * and later to refresh that list while runs are active (5.7.2). Resolves with an empty array
 * when no runs exist.
 */
export function listRuns(): Promise<RunSummary[]> {
  return request('GET', '/api/runs')
}

/**
 * Get one run with everything the run detail page shows (GET /api/runs/{runId}): its status
 * and times, environment settings, measurements, cleanup result, kill record and every test
 * case result.
 *
 * Used by the run detail store's fetchRun action (task 5.3.3) when the run detail page (5.3.4)
 * opens, and later to poll an active run until it finishes (5.7.1). Rejects with ApiError
 * status 404 when no run has this ID.
 */
export function getRun(runId: string): Promise<RunDetail> {
  return request('GET', `/api/runs/${encodeURIComponent(runId)}`)
}

/**
 * Get a run's attacker events, oldest first (GET /api/runs/{runId}/events).
 *
 * Used by the run detail store's fetchEvents action (task 5.3.3) for the event log panel on the
 * run detail page (5.3.7). Resolves with an empty array when the run has no events. Rejects with
 * ApiError status 404 when no run has this ID.
 */
export function listRunEvents(runId: string): Promise<AttackerEvent[]> {
  return request('GET', `/api/runs/${encodeURIComponent(runId)}/events`)
}

/**
 * Ask the backend to stop a pending or running run with the kill switch
 * (POST /api/runs/{runId}/kill), recording who stopped it and why.
 *
 * Used when an operator confirms the kill switch on an active run (tasks 5.4.2 and 5.4.3). The
 * backend answers once the run is killed and its environment torn down, normally within a few
 * seconds; fetch the run again (getRun) to see its cleanup result. If another kill request is
 * still stopping the run, the answer's status is still pending or running. Rejects with ApiError
 * status 404 for an unknown run, 409 when the run is not pending or running, 422 when the reason
 * is empty, and 502 when the run's environment couldn't be reached (the run stays active).
 */
export function killRun(runId: string, body: KillRequest): Promise<KillResponse> {
  return request('POST', `/api/runs/${encodeURIComponent(runId)}/kill`, body)
}

/**
 * Get every range and the run it belongs to, the ones that need attention first (GET /api/ranges).
 *
 * Used by the system store's fetchRanges action (task 5.11.2) for the System page. Listing runs
 * several Docker commands for each range, so call it when the page opens or the operator asks, not
 * on a timer. Resolves with an empty array when there are no ranges. Rejects with ApiError status
 * 502 when Docker can't be reached.
 */
export function listRanges(): Promise<RangeSummary[]> {
  return request('GET', '/api/ranges')
}

/**
 * Get one range with its containers, network and times, and its current CPU and memory while it's
 * running (GET /api/ranges/{rangeId}). Measuring takes a few seconds.
 *
 * Used by the system store when the operator selects a range (task 5.11.2). Rejects with ApiError
 * status 404 when no range has this ID, and 502 when Docker can't be reached.
 */
export function getRange(rangeId: string): Promise<RangeDetail> {
  return request('GET', `/api/ranges/${encodeURIComponent(rangeId)}`)
}

/**
 * Get how many saved scenarios are approved, waiting for approval and rejected
 * (GET /api/scenarios/approval-counts).
 *
 * Used by the system store for the System page's scenario panel (task 5.11.3).
 */
export function getApprovalCounts(): Promise<ApprovalCounts> {
  return request('GET', '/api/scenarios/approval-counts')
}

/**
 * Get every saved scenario, oldest first, with its target template, approval status and number of
 * runs (GET /api/scenarios). Given an approval status, only the scenarios with that status.
 *
 * Used by the scenarios store's fetchScenarios action (task 5.5.6) for the Scenarios page. Resolves
 * with an empty array when there are none.
 */
export function listScenarios(approvalStatus?: ApprovalStatus): Promise<ScenarioSummary[]> {
  const query = approvalStatus ? `?approval_status=${encodeURIComponent(approvalStatus)}` : ''
  return request('GET', `/api/scenarios${query}`)
}

/**
 * Get the scenario format (GET /api/scenarios/schema): the JSON Schema in data/scenario.schema.json
 * that saving a scenario checks it against, read by the backend each time, with the target templates
 * saving accepts listed under target_template.
 *
 * Used by the scenario form store (task 5.5.2), which draws the New scenario form from it. Rejects
 * with ApiError status 500 when the backend can't find or read the file.
 */
export function getScenarioSchema(): Promise<ScenarioSchema> {
  return request('GET', '/api/scenarios/schema')
}

/**
 * Get the example scenarios the New scenario form can start from (GET /api/scenarios/examples): the
 * repo's example files, then the AI planner's templates, each one that passes the scenario check.
 *
 * Used by the scenario form store (task 5.5.2) for the page's "Start from an example" list.
 */
export function listExampleScenarios(): Promise<ExampleScenario[]> {
  return request('GET', '/api/scenarios/examples')
}

/**
 * Save a scenario a person wrote (POST /api/scenarios). It's saved approved, so it can be run.
 *
 * Used by the scenario form store when the operator selects Save on the New scenario page (task
 * 5.5.2). Rejects with ApiError status 422 when the scenario isn't valid, with each problem and its
 * field in errors; 409 when its scenario_id is already saved or another scenario uses its
 * scenario_name; and 503 when the database can't be reached. Nothing is saved then.
 */
export function saveScenario(scenario: Record<string, unknown>): Promise<SavedScenario> {
  return request('POST', '/api/scenarios', scenario)
}

/**
 * Have AI draft a scenario for a goal, and save the draft waiting for approval
 * (POST /api/scenarios/drafts). It can't be run until a person approves it on its review page.
 *
 * Used by the scenario form store when the operator selects Draft with AI on the New scenario page.
 * With mode "template" (task 5.5.2) the goal is one of the goals the AI templates support
 * (ExampleScenario.supported_goals), and the AI planner copies that template. With mode "write" (3.7)
 * the goal is in the operator's own words, and the AI writes the test cases and steps itself.
 * Drafting can take a minute or two. Rejects with ApiError status 422 when the goal is blank or too
 * long, the AI planner has no template for it, or the AI says the target can't check it; 500 when the
 * AI's authoring policy can't be loaded; 502 when the AI's answer can't be used; 503 when Ollama or the
 * database can't be reached; and 504 when Ollama takes too long. Nothing is saved then.
 */
export function draftScenario(goal: string, mode: DraftMode = 'template'): Promise<SavedDraft> {
  return request('POST', '/api/scenarios/drafts', { goal, mode })
}

/**
 * Try a draft waiting for approval once on a temporary range (POST /api/scenarios/{scenarioId}/trial),
 * to see how each of its test cases turns out. Nothing is saved, and the range is removed again.
 *
 * Used by the scenario detail store when the operator selects Try it on a draft's review page (3.7).
 * A trial can take a couple of minutes. Rejects with ApiError status 404 when no saved scenario has
 * this ID, 409 when it isn't waiting for approval or another draft is being tried, and 503 when the
 * database can't be reached.
 */
export function tryScenario(scenarioId: string): Promise<ScenarioTrial> {
  return request('POST', `/api/scenarios/${encodeURIComponent(scenarioId)}/trial`)
}

/**
 * Get one saved scenario: its settings and test cases as saved, and its approval decision
 * (GET /api/scenarios/{scenarioId}).
 *
 * Used by the scenario detail store's fetchScenario action (task 5.5.6) when a scenario's page
 * opens. Rejects with ApiError status 404 when no saved scenario has this ID.
 */
export function getScenario(scenarioId: string): Promise<SavedScenarioDetail> {
  return request('GET', `/api/scenarios/${encodeURIComponent(scenarioId)}`)
}

/**
 * Start a run of an approved saved scenario (POST /api/scenarios/{scenarioId}/runs) and get the
 * new run, which is pending.
 *
 * Used by the scenario detail store's startRun action when the operator selects Run on a
 * scenario's page (task 5.5.4), or runs it with other settings (5.8.3): without settings the run
 * has the scenario's own, and with them, the profile and number of replicas they give. The backend
 * carries the run out in the background, so open the run's page (getRun) to follow it. Rejects with
 * ApiError status 404 when no saved scenario has this ID, 409 when the scenario is waiting for
 * approval or rejected, or its settings can't be used for a run, and 422 when the settings given
 * aren't ones a run can have.
 */
export function startRun(scenarioId: string, settings?: RunSettings): Promise<RunSummary> {
  return request('POST', `/api/scenarios/${encodeURIComponent(scenarioId)}/runs`, settings)
}

/**
 * Run an approved saved scenario once with each of several settings, to compare the runs
 * (POST /api/scenarios/{scenarioId}/runs/compare, 5.8.4), and get the new runs, pending, in the
 * order of the settings. The backend carries them out one after another.
 *
 * Used by the scenario detail store when the operator runs a scenario with more than one settings
 * (5.8.4); the comparison page (5.8.1) then opens with the runs. Rejects with ApiError status 404 and
 * 409 as startRun does, and 422 for fewer than 2 or more than 4 settings, or two that give the same
 * environment. Nothing is created when it rejects.
 */
export function startRunsToCompare(scenarioId: string, settings: RunSettings[]): Promise<RunsToCompare> {
  return request('POST', `/api/scenarios/${encodeURIComponent(scenarioId)}/runs/compare`, { settings })
}

/**
 * Approve a saved scenario that is waiting for approval, so it can be run
 * (POST /api/scenarios/{scenarioId}/approve). The backend records who approved it and when, with an
 * optional note, and logs it.
 *
 * Used by the scenario detail store when the operator selects Approve on the scenario's review page
 * (task 5.5.3). Resolves with the decision as recorded: if the scenario was already approved, that is
 * the first approval, unchanged. Rejects with ApiError status 404 when no saved scenario has this ID,
 * 409 when it was rejected, and 422 when the name or note is empty or too long.
 */
export function approveScenario(scenarioId: string, body: ApproveRequest = {}): Promise<PlanDecision> {
  return request('POST', `/api/scenarios/${encodeURIComponent(scenarioId)}/approve`, body)
}

/**
 * Reject a saved scenario that is waiting for approval, so it can never be run
 * (POST /api/scenarios/{scenarioId}/reject). The backend records who rejected it, when and why, and
 * logs it.
 *
 * Used by the scenario detail store when the operator confirms Reject on the scenario's review page
 * (task 5.5.3). Resolves with the decision as recorded: if the scenario was already rejected, that is
 * the first rejection, unchanged. Rejects with ApiError status 404 when no saved scenario has this ID,
 * 409 when it was approved, and 422 when the reason is missing, or the reason or name is empty or too
 * long.
 */
export function rejectScenario(scenarioId: string, body: RejectRequest): Promise<PlanDecision> {
  return request('POST', `/api/scenarios/${encodeURIComponent(scenarioId)}/reject`, body)
}

/**
 * Get whether the AI planner's Ollama service is available and its model installed
 * (GET /api/ollama/status).
 *
 * Used by the system store for the System page's AI planner panel (task 5.11.3). Rejects with
 * ApiError status 503 when Ollama can't be reached, 504 when it takes too long, and 502 when its
 * answer isn't valid.
 */
export function getOllamaStatus(): Promise<OllamaStatus> {
  return request('GET', '/api/ollama/status')
}

/**
 * Send one API request and return the parsed JSON response. Every public function above goes
 * through here, so the data source, URL building, JSON handling and error handling live in one
 * place.
 *
 * In mock mode the request is answered by ./mock.ts from the fixtures, with no network request.
 * Otherwise it is sent with fetch, and any failure (the server can't be reached, a 4xx or 5xx
 * status, or a body that isn't JSON) becomes an ApiError.
 */
async function request<T>(method: 'GET' | 'POST', path: string, body?: unknown): Promise<T> {
  if (isMockMode) {
    // Loaded only in mock mode, so production builds don't include the fixtures.
    const { mockRequest } = await import('./mock')
    return mockRequest(method, path, body) as Promise<T>
  }

  let response: Response
  try {
    response = await fetch(API_BASE_URL + path, {
      method,
      headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
    })
  } catch {
    // fetch only throws when no response arrived at all, e.g. the server is unreachable.
    throw new ApiError(0, NO_ANSWER, [], true)
  }

  const data: unknown = await response.json().catch(() => undefined)
  if (!response.ok) {
    // 502-504 without a FastAPI error body come from a proxy (Vite in development, nginx in
    // the container) when the backend is down. The backend's own 502 and 503 have a message.
    const detail = errorDetail(data)
    const noAnswer = detail === undefined && [502, 503, 504].includes(response.status)
    const fallback = noAnswer ? NO_ANSWER : `Request failed (${response.status}).`
    throw new ApiError(response.status, detail ?? fallback, fieldErrors(data), noAnswer)
  }
  if (data === undefined) {
    throw new ApiError(0, 'The API server returned a response that is not valid JSON.')
  }
  return data as T
}

/**
 * Extract the message from a FastAPI error body, if there is one. FastAPI returns
 * {"detail": "message"} for errors the API raises (404, 409, 502, 503) and {"detail": [...]} with
 * one entry per invalid field for request validation errors (422); the entries' messages are
 * joined into one string.
 */
function errorDetail(data: unknown): string | undefined {
  if (typeof data !== 'object' || data === null || !('detail' in data)) return undefined
  const { detail } = data
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) {
    return detail.map((item) => (typeof item?.msg === 'string' ? item.msg : String(item))).join('; ')
  }
  return undefined
}

/**
 * The problems an invalid scenario's 422 lists with their fields ({"detail": "...", "errors": [...]},
 * ScenarioInvalid in the contract), or an empty array for any other error body.
 */
function fieldErrors(data: unknown): FieldError[] {
  if (typeof data !== 'object' || data === null || !('errors' in data) || !Array.isArray(data.errors)) return []
  return data.errors.filter(
    (item): item is FieldError =>
      typeof item?.path === 'string' && typeof item.message === 'string' && typeof item.type === 'string',
  )
}

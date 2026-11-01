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

import type { AttackerEvent, KillRequest, KillResponse, RunDetail, RunSummary } from './types'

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

/**
 * The error every client function rejects with when a request fails.
 *
 * - status: the HTTP status code (for example 404 "run not found", 409 "run is not active",
 *   422 "invalid request", 502 "the run's environment couldn't be reached"), or 0 when the
 *   backend could not be reached or did not return valid JSON.
 * - detail: a message suitable for showing to the user. It is the backend's own error message
 *   when there is one.
 *
 * Stores catch ApiError and keep detail in their error state for pages to display; a store can
 * also check status, for example to show a "Run not found" page on 404.
 */
export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly detail: string,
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
    throw new ApiError(0, 'Could not reach the API server.')
  }

  const data: unknown = await response.json().catch(() => undefined)
  if (!response.ok) {
    // 502-504 without a FastAPI error body come from a proxy (Vite in development, nginx in
    // the container) when the backend is down. The backend's own 502 and 503 have a message.
    const fallback = [502, 503, 504].includes(response.status)
      ? `Could not reach the API server (${response.status}).`
      : `Request failed (${response.status}).`
    throw new ApiError(response.status, errorDetail(data) ?? fallback)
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

// Run detail store (task 5.3.3).
//
// Holds the run that the run detail page (5.3.4) is showing, and its attacker events for the
// event log panel (5.3.7), with the request state around each, and sends the kill switch's
// requests (5.4.2). Pages call fetchRun(), fetchEvents() and killRun() and display the state
// below; they never call the API client themselves.
//
//   Pages  ->  this store  ->  API client (src/api/client.ts)  ->  backend API or mock data
//
// The run and its events are loaded separately, so a failure loading events doesn't hide the
// rest of the run detail page.

import { defineStore } from 'pinia'
import { ref } from 'vue'

import { ApiError, getRun, killRun as requestKill, listRunEvents } from '@/api/client'
import type { AttackerEvent, RunDetail } from '@/api/types'

// How a Pinia store works: defineStore runs this setup function once, the first time any page
// calls useRunDetailStore(), and every later call returns that same store. Each ref() below
// becomes a piece of shared state, and each function becomes an action that changes it. Because
// the state is reactive, the run detail page updates automatically when an action changes it.
// Only what the function returns at the end is visible to pages.
export const useRunDetailStore = defineStore('runDetail', () => {
  /** The run being shown, or null before it loads, after a failed load or when not found. */
  const run = ref<RunDetail | null>(null)

  /** True while a fetchRun request is in progress. */
  const loading = ref(false)

  /** Message for the page to show when the last fetchRun failed for a reason other than 404. */
  const error = ref<string | null>(null)

  /**
   * True when the API reported that no run has the requested ID (404), so the page can show
   * "Run not found" with a link back to the runs list (5.3.4) instead of a general error.
   */
  const notFound = ref(false)

  /** When the run last loaded, as an ISO timestamp; null before that and after a failed load. */
  const checkedAt = ref<string | null>(null)

  /** The run's attacker events, oldest first. Empty when the run has no events. */
  const events = ref<AttackerEvent[]>([])

  /** True while a fetchEvents request is in progress. */
  const eventsLoading = ref(false)

  /** Message for the event log panel to show when the last fetchEvents failed. */
  const eventsError = ref<string | null>(null)

  /**
   * True while a killRun is in progress: from sending the kill request until the run has reloaded
   * afterwards. Until then the run still looks active, so the kill switch keeps its Kill run button
   * busy rather than offering to kill the run again.
   */
  const killing = ref(false)

  /** Message for the kill switch dialog when the last killRun failed (5.4.3), or null. */
  const killError = ref<string | null>(null)

  /**
   * True when a kill request was just accepted but another request is still stopping the run, so
   * it stays pending or running for a few seconds. The kill switch uses this to show "Kill
   * requested…" instead of offering to kill the run again. Every fresh load of the run clears it,
   * so the button can't stay locked if that other request fails or never finishes.
   */
  const killRequested = ref(false)

  /** Increase with each request, so only the latest one updates the store. */
  let latestRunRequest = 0
  let latestEventsRequest = 0

  /** The run ID the state above belongs to: the ID passed to the latest fetchRun. */
  let currentRunId: string | null = null

  /**
   * Load one run (GET /api/runs/{runId}) into run.
   *
   * Called by the run detail page when it opens (5.3.4), and later on a timer while the run is
   * active (5.7.1). When runId is a different run from the last one requested, the old run, its
   * events and any error or not-found state are cleared right away, so the page never shows one
   * run's data or error under another run's ID. When it is the same run (a refresh, or Try
   * again), the current data or error stays in place until the new result arrives.
   *
   * On success, run holds the run and error and notFound are cleared. On a 404, notFound is set.
   * On any other failure, error holds a message the page can display. In both failure cases run
   * is cleared. Never throws.
   */
  async function fetchRun(runId: string): Promise<void> {
    // Number this request. If fetchRun is called again before this one finishes (for example
    // the user opens another run), the newer call gets a higher number and this result is
    // discarded below.
    const request = ++latestRunRequest
    // Opening a different run: clear everything from the previous run now, before the new run
    // arrives. This compares with the last requested ID rather than run.run_id, because after a
    // failed load run is null but its error or not-found state is still showing.
    if (runId !== currentRunId) {
      currentRunId = runId
      run.value = null
      checkedAt.value = null
      error.value = null
      notFound.value = false
      events.value = []
      eventsError.value = null
      killError.value = null
    }
    killRequested.value = false
    loading.value = true
    try {
      // Wait for the API client; it returns the run or throws an ApiError.
      const result = await getRun(runId)
      if (request !== latestRunRequest) return
      run.value = result
      checkedAt.value = new Date().toISOString()
      error.value = null
      notFound.value = false
    } catch (caught) {
      if (request !== latestRunRequest) return
      run.value = null
      checkedAt.value = null
      // A 404 means the ID doesn't exist, which the page shows as "Run not found" rather than
      // as an error. Any other failure (server down, 5xx) goes into error instead.
      notFound.value = caught instanceof ApiError && caught.status === 404
      error.value = notFound.value ? null : errorMessage(caught, 'Something went wrong loading the run.')
    } finally {
      // Runs after success or failure. Only the latest request turns loading off.
      if (request === latestRunRequest) loading.value = false
    }
  }

  /**
   * Load a run's attacker events (GET /api/runs/{runId}/events) into events.
   *
   * Called by the run detail page alongside fetchRun, for the event log panel (5.3.7). On
   * success, events holds the events and eventsError is cleared. On failure, events is cleared
   * and eventsError holds a message the panel can display; a 404 also sets notFound, since it
   * means no run has this ID. Never throws.
   */
  async function fetchEvents(runId: string): Promise<void> {
    // Same pattern as fetchRun, with its own request numbers and state, so loading events and
    // loading the run don't interfere with each other.
    const request = ++latestEventsRequest
    eventsLoading.value = true
    try {
      const result = await listRunEvents(runId)
      if (request !== latestEventsRequest) return
      events.value = result
      eventsError.value = null
    } catch (caught) {
      if (request !== latestEventsRequest) return
      events.value = []
      // A 404 here also means the run doesn't exist, so set the same flag fetchRun uses.
      if (caught instanceof ApiError && caught.status === 404) notFound.value = true
      eventsError.value = errorMessage(caught, 'Something went wrong loading the events.')
    } finally {
      if (request === latestEventsRequest) eventsLoading.value = false
    }
  }

  /**
   * Ask the backend to kill a pending or running run (POST /api/runs/{runId}/kill), recording why
   * and, optionally, who. Called by the kill switch when the operator confirms (5.4.2).
   *
   * Returns true when the request was accepted: the run and its events are reloaded, so the page
   * shows the kill record and everything recorded up to the kill (5.4.3), and killRequested is set
   * if another request is still stopping the run. Returns false when it failed, with killError
   * holding the API's message for the dialog
   * (5.4.3). A 409 (the run already finished) or 404 (it no longer exists) means the page is out of
   * date, so the run and its events are reloaded to show their real state; other failures, such as
   * the run's environment or the server being unreachable, leave the page as it is, so the run
   * stays active. Never throws.
   */
  async function killRun(runId: string, reason: string, requestedBy?: string): Promise<boolean> {
    killing.value = true
    killError.value = null
    try {
      let failure: string | null = null
      let reload = true
      try {
        await requestKill(runId, { reason, requested_by: requestedBy })
      } catch (caught) {
        failure = errorMessage(caught, 'Something went wrong sending the kill request.')
        reload = caught instanceof ApiError && (caught.status === 409 || caught.status === 404)
      }
      // Leave the state alone if the operator has opened a different run in the meantime.
      if (runId !== currentRunId) return failure === null
      killError.value = failure
      if (reload) await Promise.all([fetchRun(runId), fetchEvents(runId)])
      if (failure === null && runId === currentRunId) killRequested.value = isBeingKilled(run.value)
      return failure === null
    } finally {
      // Only now, once the run has reloaded: before that it still looks active, and a second click
      // on Kill run would send a second kill request.
      killing.value = false
    }
  }

  return {
    run,
    loading,
    error,
    notFound,
    checkedAt,
    events,
    eventsLoading,
    eventsError,
    killing,
    killError,
    killRequested,
    fetchRun,
    fetchEvents,
    killRun,
  }
})

/** The run is still active but already has a kill record, so a kill request is stopping it. */
function isBeingKilled(run: RunDetail | null): boolean {
  if (run === null || run.killed_at === null) return false
  return run.status === 'pending' || run.status === 'running'
}

/** The message to show for a failed request: the API's message, or a fallback. */
function errorMessage(caught: unknown, fallback: string): string {
  return caught instanceof ApiError ? caught.detail : fallback
}

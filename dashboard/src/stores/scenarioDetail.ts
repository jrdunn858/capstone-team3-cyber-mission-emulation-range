// Scenario detail store (tasks 5.5.6, 5.5.4, 5.5.3, 5.8.3, 5.8.4 and 3.7).
//
// Holds the saved scenario a scenario's page or review page is showing, with its approval decision
// and the request state around it, as the run detail store does for a run. It sends the Run button's
// request (5.5.4), Run with…'s (5.8.3, 5.8.4), the review page's Approve and Reject (5.5.3), and its
// Try it (3.7), keeping the trial's results while that scenario is shown, and loads the target
// templates Run with… offers (1.8.1). The pages call fetchScenario(), startRun(), startRunsToCompare(),
// fetchTargetTemplates(), approve(), reject() and tryDraft() and display the state below; they never
// call the API client themselves. Both pages use this one store, so a decision made on the review page
// is already on the scenario's page when it opens.
//
//   Pages  ->  this store  ->  API client (src/api/client.ts)  ->  backend API or mock data

import { defineStore } from 'pinia'
import { ref } from 'vue'

import {
  ApiError,
  approveScenario,
  getScenario,
  getScenarioSchema,
  rejectScenario,
  startRun as requestRun,
  startRunsToCompare as requestRunsToCompare,
  tryScenario,
} from '@/api/client'
import type { PlanDecision, RunSettings, SavedScenarioDetail, ScenarioTrial } from '@/api/types'
import { targetTemplatesOf } from '@/utils/runSettings'

// Built like the run detail store (stores/runDetail.ts).
export const useScenarioDetailStore = defineStore('scenarioDetail', () => {
  /** The scenario being shown, or null before it loads, after a failed load or when not found. */
  const detail = ref<SavedScenarioDetail | null>(null)

  /** True while a fetchScenario request is in progress. */
  const loading = ref(false)

  /** Message for the page to show when the last fetchScenario failed for a reason other than 404. */
  const error = ref<string | null>(null)

  /**
   * True when the API reported that no saved scenario has the requested ID (404), so the page can
   * show "Scenario not found" instead of a general error.
   */
  const notFound = ref(false)

  /** When the scenario last loaded, as an ISO timestamp; null before that and after a failed load. */
  const checkedAt = ref<string | null>(null)

  /** True while a startRun request is in progress. */
  const starting = ref(false)

  /** Message for the page to show when the last startRun failed (5.5.4), or null. */
  const startError = ref<string | null>(null)

  /**
   * The target templates Run with… offers a run (1.8.1), as the scenario format lists them; null until
   * they've loaded (fetchTargetTemplates).
   */
  const targetTemplates = ref<string[] | null>(null)

  /** Why the target templates couldn't be loaded, or null. Run with… then offers only the scenario's own. */
  const targetTemplatesError = ref<string | null>(null)

  /** True while a fetchTargetTemplates request is in progress. */
  let loadingTargetTemplates = false

  /** True while an approve or reject request is in progress (5.5.3). */
  const deciding = ref(false)

  /** Message for the review page to show when the last approve or reject failed (5.5.3), or null. */
  const decisionError = ref<string | null>(null)

  /** True while a tryDraft request is in progress (3.7). */
  const trying = ref(false)

  /** The last trial of the scenario being shown (3.7), or null before one, after a failed one, or for another scenario. */
  const trial = ref<ScenarioTrial | null>(null)

  /** Message for the review page to show when the last tryDraft failed (3.7), or null. */
  const trialError = ref<string | null>(null)

  /** Increases with each fetchScenario call, so only the latest request updates the store. */
  let latestRequest = 0

  /** The scenario ID of the latest fetchScenario call. */
  let currentScenarioId: string | null = null

  /**
   * Load one saved scenario from the API (GET /api/scenarios/{scenarioId}) into detail.
   *
   * Called by the scenario's page when it opens, when its ID in the URL changes and on Refresh. On
   * failure, detail is cleared, and either notFound is set (404) or error holds a message the page
   * can display. Never throws.
   */
  async function fetchScenario(scenarioId: string): Promise<void> {
    const request = ++latestRequest
    // A message from an earlier Run, Approve or Reject goes when a page loads the scenario again.
    startError.value = null
    decisionError.value = null
    // Opening another scenario: clear the previous one now, before the new one arrives, with its trial.
    if (scenarioId !== currentScenarioId) {
      currentScenarioId = scenarioId
      detail.value = null
      checkedAt.value = null
      error.value = null
      notFound.value = false
      trial.value = null
      trialError.value = null
    }
    loading.value = true
    try {
      const result = await getScenario(scenarioId)
      if (request !== latestRequest) return
      detail.value = result
      checkedAt.value = new Date().toISOString()
      error.value = null
      notFound.value = false
    } catch (caught) {
      if (request !== latestRequest) return
      detail.value = null
      checkedAt.value = null
      // A 404 means no saved scenario has this ID, which the page shows as "Scenario not found".
      notFound.value = caught instanceof ApiError && caught.status === 404
      if (notFound.value) {
        error.value = null
      } else {
        error.value = caught instanceof ApiError ? caught.detail : 'Something went wrong loading the scenario.'
      }
    } finally {
      if (request === latestRequest) loading.value = false
    }
  }

  /**
   * Load the target templates a run can be given (5.8.3 with 1.8.1): the ones the scenario format
   * (GET /api/scenarios/schema) lists under target_template, which is how the New scenario form gets
   * them. Called by the scenario's page each time Run with… opens, so the list is the backend's current
   * one. Until it answers, the last list loaded stays. If it fails, targetTemplatesError says why.
   * Never throws.
   */
  async function fetchTargetTemplates(): Promise<void> {
    if (loadingTargetTemplates) return
    loadingTargetTemplates = true
    try {
      targetTemplates.value = targetTemplatesOf(await getScenarioSchema())
      targetTemplatesError.value = null
    } catch (caught) {
      targetTemplatesError.value =
        caught instanceof ApiError ? caught.detail : 'Something went wrong loading the target templates.'
    } finally {
      loadingTargetTemplates = false
    }
  }

  /**
   * Start a run of an approved scenario (POST /api/scenarios/{scenarioId}/runs). Called by the
   * scenario's page when the operator selects Run (5.5.4), or Run with… and one settings (5.8.3):
   * without settings the run has the scenario's own, with them the target template, profile and
   * replicas they give.
   *
   * Returns the new run's ID, so the page can open the run. Returns null when it failed; see start().
   */
  async function startRun(scenarioId: string, settings?: RunSettings): Promise<string | null> {
    const run = await start(scenarioId, () => requestRun(scenarioId, settings))
    return run?.run_id ?? null
  }

  /**
   * Run an approved scenario once with each of these settings, one after another, to compare the
   * runs (POST /api/scenarios/{scenarioId}/runs/compare, 5.8.4). Called by the scenario's page when
   * the operator selects Run with… with more than one settings.
   *
   * Returns the new runs' IDs, in the order of the settings, so the page can open the comparison
   * (5.8.1). Returns null when it failed; see start().
   */
  async function startRunsToCompare(scenarioId: string, settings: RunSettings[]): Promise<string[] | null> {
    const created = await start(scenarioId, () => requestRunsToCompare(scenarioId, settings))
    return created ? created.runs.map((run) => run.run_id) : null
  }

  /**
   * Send a request that starts runs, with starting true meanwhile, and answer what it created.
   *
   * Returns null when it failed, with startError holding the API's message. A 409 (the scenario can't
   * be run as it is) or 404 (it no longer exists) can mean the page is out of date, so the scenario is
   * reloaded to show its real state. Never throws.
   */
  async function start<T>(scenarioId: string, send: () => Promise<T>): Promise<T | null> {
    starting.value = true
    startError.value = null
    try {
      return await send()
    } catch (caught) {
      // Leave the state alone if the operator has opened a different scenario in the meantime.
      if (scenarioId !== currentScenarioId) return null
      const outOfDate = caught instanceof ApiError && (caught.status === 409 || caught.status === 404)
      if (outOfDate) await fetchScenario(scenarioId)
      if (scenarioId === currentScenarioId) {
        startError.value = caught instanceof ApiError ? caught.detail : 'Something went wrong starting the run.'
      }
      return null
    } finally {
      starting.value = false
    }
  }

  /**
   * Approve a scenario that is waiting for approval (POST /api/scenarios/{scenarioId}/approve), so
   * it can be run. Called by the review page when the operator selects Approve (5.5.3). decidedBy is
   * who is approving; left out, the API records "operator". See decide() for what's returned.
   */
  function approve(scenarioId: string, decidedBy?: string): Promise<boolean> {
    return decide(scenarioId, () => approveScenario(scenarioId, { decided_by: decidedBy }))
  }

  /**
   * Reject a scenario that is waiting for approval (POST /api/scenarios/{scenarioId}/reject), so it
   * can never be run. Called by the review page when the operator confirms Reject with a reason
   * (5.5.3). See decide() for what's returned.
   */
  function reject(scenarioId: string, reason: string, decidedBy?: string): Promise<boolean> {
    return decide(scenarioId, () => rejectScenario(scenarioId, { reason, decided_by: decidedBy }))
  }

  /**
   * Send an approve or reject request, and keep the decision the API recorded.
   *
   * Returns true when it was recorded. The decision then replaces the one on the scenario being
   * shown, so the scenario's page shows it straight away. If someone made the same decision first,
   * the API answers with theirs, and that's the one shown.
   *
   * Returns false when it failed, with decisionError holding the API's message. A 409 (someone
   * decided the other way first) or 404 (the scenario no longer exists) means the page is out of
   * date, so the scenario is reloaded to show its real state. Never throws.
   */
  async function decide(scenarioId: string, send: () => Promise<PlanDecision>): Promise<boolean> {
    deciding.value = true
    decisionError.value = null
    try {
      const decision = await send()
      if (scenarioId === currentScenarioId && detail.value?.scenario.scenario_id === scenarioId) {
        detail.value = { ...detail.value, approval: decision }
      }
      return true
    } catch (caught) {
      // Leave the state alone if the operator has opened a different scenario in the meantime.
      if (scenarioId !== currentScenarioId) return false
      const outOfDate = caught instanceof ApiError && (caught.status === 409 || caught.status === 404)
      if (outOfDate) await fetchScenario(scenarioId)
      if (scenarioId === currentScenarioId) {
        decisionError.value =
          caught instanceof ApiError ? caught.detail : 'Something went wrong sending the decision.'
      }
      return false
    } finally {
      deciding.value = false
    }
  }

  /**
   * Try a draft waiting for approval once on a temporary range (POST /api/scenarios/{scenarioId}/trial).
   * Called by the review page when the operator selects Try it (3.7), after reading the commands.
   *
   * The trial's results go in trial, replacing the last one's. When it failed, trial is cleared and
   * trialError holds the API's message. A 409 (the scenario was decided meanwhile, or another draft is
   * being tried) or a 404 can mean the page is out of date, so the scenario is reloaded too. Nothing is
   * saved either way. Never throws.
   */
  async function tryDraft(scenarioId: string): Promise<void> {
    trying.value = true
    trialError.value = null
    trial.value = null
    try {
      const result = await tryScenario(scenarioId)
      if (scenarioId === currentScenarioId) trial.value = result
    } catch (caught) {
      // Leave the state alone if the operator has opened a different scenario in the meantime.
      if (scenarioId !== currentScenarioId) return
      const outOfDate = caught instanceof ApiError && (caught.status === 409 || caught.status === 404)
      if (outOfDate) await fetchScenario(scenarioId)
      if (scenarioId === currentScenarioId) {
        trialError.value = caught instanceof ApiError ? caught.detail : 'Something went wrong trying the draft.'
      }
    } finally {
      trying.value = false
    }
  }

  return {
    detail,
    loading,
    error,
    notFound,
    checkedAt,
    starting,
    startError,
    targetTemplates,
    targetTemplatesError,
    deciding,
    decisionError,
    trying,
    trial,
    trialError,
    fetchScenario,
    fetchTargetTemplates,
    startRun,
    startRunsToCompare,
    approve,
    reject,
    tryDraft,
  }
})

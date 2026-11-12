// Scenario detail store (task 5.5.6).
//
// Holds the saved scenario a scenario's page is showing, with its approval decision and the request
// state around it, as the run detail store does for a run. The page calls fetchScenario() and
// displays the state below; it never calls the API client itself.
//
//   Pages  ->  this store  ->  API client (src/api/client.ts)  ->  backend API or mock data

import { defineStore } from 'pinia'
import { ref } from 'vue'

import { ApiError, getScenario } from '@/api/client'
import type { SavedScenarioDetail } from '@/api/types'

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
    // Opening another scenario: clear the previous one now, before the new one arrives.
    if (scenarioId !== currentScenarioId) {
      currentScenarioId = scenarioId
      detail.value = null
      checkedAt.value = null
      error.value = null
      notFound.value = false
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

  return { detail, loading, error, notFound, checkedAt, fetchScenario }
})

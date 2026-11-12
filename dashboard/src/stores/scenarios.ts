// Scenarios store (task 5.5.6).
//
// Holds the saved scenarios for the Scenarios page and the request state around them, as the runs
// store does for runs. The page calls fetchScenarios() and displays scenarios, loading and error; it
// never calls the API client itself.
//
//   Pages  ->  this store  ->  API client (src/api/client.ts)  ->  backend API or mock data

import { defineStore } from 'pinia'
import { ref } from 'vue'

import { ApiError, listScenarios } from '@/api/client'
import type { ApprovalStatus, ScenarioSummary } from '@/api/types'

// Built like the runs store (stores/runs.ts), which explains how a Pinia setup store works.
export const useScenariosStore = defineStore('scenarios', () => {
  /** Saved scenarios, oldest first. Empty before the first load and after a failed load. */
  const scenarios = ref<ScenarioSummary[]>([])

  /** The approval status the list holds, or null for every scenario. */
  const approvalStatus = ref<ApprovalStatus | null>(null)

  /** True while a fetchScenarios request is in progress. The list stays in place meanwhile. */
  const loading = ref(false)

  /**
   * Message for the page to show when the last fetchScenarios failed, or null. When it is set,
   * scenarios is empty, so the page checks error before saying there are no scenarios.
   */
  const error = ref<string | null>(null)

  /** When the list last loaded, as an ISO timestamp; null before that and after a failed load. */
  const checkedAt = ref<string | null>(null)

  /** Increases with each fetchScenarios call, so only the latest request updates the store. */
  let latestRequest = 0

  /**
   * Load the saved scenarios from the API (GET /api/scenarios) into scenarios: every one, or only
   * those with the given approval status.
   *
   * Called by the Scenarios page when it opens, when its filter changes and on Refresh. On failure,
   * scenarios is cleared and error holds a message the page can display. Never throws.
   */
  async function fetchScenarios(status: ApprovalStatus | null = null): Promise<void> {
    const request = ++latestRequest
    // Another filter: clear the old list now, so its scenarios don't show under the new filter.
    if (status !== approvalStatus.value) {
      approvalStatus.value = status
      scenarios.value = []
      checkedAt.value = null
    }
    loading.value = true
    try {
      const result = await listScenarios(status ?? undefined)
      // Ignore the response if a newer fetchScenarios started meanwhile.
      if (request !== latestRequest) return
      scenarios.value = result
      error.value = null
      checkedAt.value = new Date().toISOString()
    } catch (caught) {
      if (request !== latestRequest) return
      scenarios.value = []
      checkedAt.value = null
      error.value = caught instanceof ApiError ? caught.detail : 'Something went wrong loading the scenarios.'
    } finally {
      if (request === latestRequest) loading.value = false
    }
  }

  return { scenarios, approvalStatus, loading, error, checkedAt, fetchScenarios }
})

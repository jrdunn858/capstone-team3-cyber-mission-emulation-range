// Runs store (task 5.2.2).
//
// Holds the list of runs for the runs list page (5.2.3) and the request state around it, so
// pages read one shared copy instead of each calling the API. Pages call fetchRuns() and
// display runs, loading and error; they never call the API client themselves.
//
//   Pages  ->  this store  ->  API client (src/api/client.ts)  ->  backend API or mock data

import { defineStore } from 'pinia'
import { ref } from 'vue'

import { ApiError, listRuns } from '@/api/client'
import type { RunSummary } from '@/api/types'

// How a Pinia store works: defineStore runs this setup function once, the first time any page
// calls useRunsStore(), and every later call returns that same store. Each ref() below becomes
// a piece of shared state, and each function becomes an action that changes it. Because the
// state is reactive, any page displaying runs, loading or error updates automatically when an
// action changes them. Only what the function returns at the end is visible to pages.
export const useRunsStore = defineStore('runs', () => {
  /** Run summaries, newest first. Empty before the first load and after a failed load. */
  const runs = ref<RunSummary[]>([])

  /**
   * True while a fetchRuns request is in progress. The current runs stay in place until the
   * new list arrives, so pages don't flicker when the list is refreshed.
   */
  const loading = ref(false)

  /**
   * Message for the page to show when the last fetchRuns failed, or null. When it is set, runs
   * is empty, so a page should check error before showing "No runs yet" (5.2.5).
   */
  const error = ref<string | null>(null)

  /** When the list last loaded, as an ISO timestamp; null before that and after a failed load. */
  const checkedAt = ref<string | null>(null)

  /** Increases with each fetchRuns call, so only the latest request updates the store. */
  let latestRequest = 0

  /**
   * Load the runs list from the API (GET /api/runs) into runs.
   *
   * Called by the runs list page when it opens (5.2.3), and later on a timer while runs are
   * active (5.7.2). On success, runs holds the returned list and error is cleared. On failure,
   * runs is cleared and error holds a message the page can display, so the page shows an
   * error banner and no table (5.2.5). Never throws.
   */
  async function fetchRuns(): Promise<void> {
    // Number this request. If fetchRuns is called again before this one finishes, the newer
    // call gets a higher number, and this one's result is discarded below.
    const request = ++latestRequest
    loading.value = true
    try {
      // Wait for the API client; it returns the list or throws an ApiError.
      const result = await listRuns()
      // Ignore the response if a newer fetchRuns started meanwhile, e.g. an overlapping refresh.
      if (request !== latestRequest) return
      runs.value = result
      error.value = null
      checkedAt.value = new Date().toISOString()
    } catch (caught) {
      // The request failed. Unless a newer request has taken over, clear the list and keep a
      // message for the page: the API's own message, or a general one for unexpected errors.
      if (request !== latestRequest) return
      runs.value = []
      checkedAt.value = null
      error.value = caught instanceof ApiError ? caught.detail : 'Something went wrong loading the runs.'
    } finally {
      // Runs after success or failure. Only the latest request turns loading off, so a slow
      // older request finishing can't hide the loading state of a newer one.
      if (request === latestRequest) loading.value = false
    }
  }

  return { runs, loading, error, checkedAt, fetchRuns }
})

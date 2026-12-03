// Run comparison store (tasks 5.8.1 and 5.8.2).
//
// Holds the runs the comparison page shows side by side, each loaded from GET /api/runs/{run_id},
// and, for the run page's Compare with…, the other runs of its scenario to choose from. The pages call
// fetchRuns() and fetchOtherRuns() and display the state below; they never call the API client
// themselves.
//
//   Pages  ->  this store  ->  API client (src/api/client.ts)  ->  backend API or mock data

import { defineStore } from 'pinia'
import { ref } from 'vue'

import { ApiError, getRun, listRuns } from '@/api/client'
import type { RunDetail } from '@/api/types'

/** How many of a scenario's other runs Compare with… offers: the newest ones. */
export const OTHER_RUNS_SHOWN = 10

/** Why a run couldn't be loaded, in words the page can show. */
function whyNotLoaded(runId: string, caught: unknown): string {
  if (caught instanceof ApiError && caught.status === 404) return `There is no run ${runId}.`
  return `Run ${runId} couldn't be loaded. ${caught instanceof ApiError ? caught.detail : 'Something went wrong.'}`
}

export const useRunCompareStore = defineStore('runCompare', () => {
  /** The IDs of the runs being compared, in the order the page shows them. */
  const runIds = ref<string[]>([])

  /** Each run that loaded, by ID. */
  const runs = ref<Record<string, RunDetail>>({})

  /** Why each run that didn't load couldn't be, by ID. */
  const failures = ref<Record<string, string>>({})

  /** True while fetchRuns is loading. */
  const loading = ref(false)

  /** When the runs last loaded, as an ISO timestamp; null before that. */
  const checkedAt = ref<string | null>(null)

  /** The scenario's other runs, newest first, for Compare with… (5.8.2). */
  const otherRuns = ref<RunDetail[]>([])

  /** True while fetchOtherRuns is loading. */
  const otherRunsLoading = ref(false)

  /** Why the other runs couldn't be listed, or null. */
  const otherRunsError = ref<string | null>(null)

  /** Increases with each fetchRuns call, so only the latest request updates the store. */
  let latestRequest = 0

  /** Increases with each fetchOtherRuns call, likewise. */
  let latestOthersRequest = 0

  /**
   * Load these runs (GET /api/runs/{run_id} for each, at the same time) for the comparison page
   * (5.8.1). Called when the page opens, when the runs in its URL change and on Refresh. A run that
   * can't be loaded is left out of runs, with the reason in failures; the others still show. Never
   * throws.
   */
  async function fetchRuns(ids: string[]): Promise<void> {
    const request = ++latestRequest
    // Other runs than last time: clear the old ones now, before the new ones arrive.
    if (ids.join(',') !== runIds.value.join(',')) {
      runIds.value = [...ids]
      runs.value = {}
      failures.value = {}
      checkedAt.value = null
    }
    loading.value = true
    const answers = await Promise.allSettled(ids.map((id) => getRun(id)))
    if (request !== latestRequest) return
    const loaded: Record<string, RunDetail> = {}
    const failed: Record<string, string> = {}
    answers.forEach((answer, index) => {
      const id = ids[index]!
      if (answer.status === 'fulfilled') loaded[id] = answer.value
      else failed[id] = whyNotLoaded(id, answer.reason)
    })
    runs.value = loaded
    failures.value = failed
    checkedAt.value = new Date().toISOString()
    loading.value = false
  }

  /**
   * Load the other runs of a scenario for Compare with… on a run's page (5.8.2): the newest
   * OTHER_RUNS_SHOWN of them, each in full, so their settings can be shown. Runs that can't be loaded
   * are left out. Never throws: if the runs can't be listed, otherRunsError says why.
   */
  async function fetchOtherRuns(scenarioId: string, runId: string): Promise<void> {
    const request = ++latestOthersRequest
    otherRunsLoading.value = true
    otherRunsError.value = null
    otherRuns.value = []
    try {
      const others = (await listRuns())
        .filter((run) => run.scenario_id === scenarioId && run.run_id !== runId)
        .slice(0, OTHER_RUNS_SHOWN)
      const answers = await Promise.allSettled(others.map((run) => getRun(run.run_id)))
      if (request !== latestOthersRequest) return
      otherRuns.value = answers.flatMap((answer) => (answer.status === 'fulfilled' ? [answer.value] : []))
    } catch (caught) {
      if (request !== latestOthersRequest) return
      otherRunsError.value = caught instanceof ApiError ? caught.detail : "The scenario's other runs couldn't be listed."
    } finally {
      if (request === latestOthersRequest) otherRunsLoading.value = false
    }
  }

  return {
    runIds,
    runs,
    failures,
    loading,
    checkedAt,
    otherRuns,
    otherRunsLoading,
    otherRunsError,
    fetchRuns,
    fetchOtherRuns,
  }
})

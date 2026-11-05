// System store (task 5.11.2).
//
// Holds what the System page shows, with the request state around each: the ranges, the range the
// operator has selected, the AI planner's status and the scenario counts. Pages call the actions
// below and display the state; they never call the API client themselves.
//
//   Pages  ->  this store  ->  API client (src/api/client.ts)  ->  backend API or mock data
//
// Each of these loads separately, so a slow or failed one doesn't hold up or hide the others.
// Nothing here runs on a timer: listing ranges runs several Docker commands for each one, so the page
// loads them only when it opens or the operator asks.

import { defineStore } from 'pinia'
import { ref } from 'vue'

import { ApiError, getApprovalCounts, getOllamaStatus, getRange, listRanges } from '@/api/client'
import type { ApprovalCounts, OllamaStatus, RangeDetail, RangeSummary } from '@/api/types'

export const useSystemStore = defineStore('system', () => {
  /** Every range, the ones that need attention first. Empty after a failed load. */
  const ranges = ref<RangeSummary[]>([])

  /**
   * True while a fetchRanges request is in progress, including the reload of the selected range.
   * The current ranges stay in place until the new list arrives, so a refresh doesn't flicker.
   */
  const loading = ref(false)

  /**
   * Message for the page to show when the last fetchRanges failed, or null. When it is set, ranges
   * is empty, so a page should check error before showing "no ranges".
   */
  const error = ref<string | null>(null)

  /** When the list last loaded, as an ISO timestamp; null before that and after a failed load. */
  const checkedAt = ref<string | null>(null)

  /** The ID of the range the operator selected, or null. */
  const selectedId = ref<string | null>(null)

  /** The selected range's details, or null before they load, after a failed load or when not found. */
  const selected = ref<RangeDetail | null>(null)

  /** True while the selected range's details are loading. */
  const selectedLoading = ref(false)

  /** Message for the details panel when the selected range's details failed to load, or null. */
  const selectedError = ref<string | null>(null)

  /** True when the API says the selected range no longer exists, though the table still lists it. */
  const selectedNotFound = ref(false)

  /** The AI planner's status, or null before it loads and after a failed load. */
  const ollamaStatus = ref<OllamaStatus | null>(null)

  /** True while a fetchOllamaStatus request is in progress. */
  const ollamaLoading = ref(false)

  /** The API's message when the status couldn't be read, for example because Ollama isn't running. */
  const ollamaError = ref<string | null>(null)

  /** True when the API couldn't connect to Ollama (503), so it may need installing or starting. */
  const ollamaUnreachable = ref(false)

  /** How many saved scenarios have each approval status, or null before they load and after a failed load. */
  const approvalCounts = ref<ApprovalCounts | null>(null)

  /** True while a fetchApprovalCounts request is in progress. */
  const approvalCountsLoading = ref(false)

  /** Message for the panel to show when the counts failed to load, or null. */
  const approvalCountsError = ref<string | null>(null)

  /** Increase with each request, so only the latest one updates the store. */
  let latestListRequest = 0
  let latestSelectedRequest = 0
  let latestOllamaRequest = 0
  let latestCountsRequest = 0

  /** Load everything on the page. Called when it opens and when the operator clicks Refresh. */
  function refresh(): void {
    fetchRanges()
    fetchOllamaStatus()
    fetchApprovalCounts()
  }

  /**
   * Load the ranges (GET /api/ranges) into ranges, and reload the selected range to match.
   *
   * Called by refresh and by the table's Try again. On success,
   * ranges and checkedAt are updated, and the selected range is reloaded, or the selection is
   * cleared if the range is gone. On failure, ranges and the selection are cleared and error holds a
   * message the page can display. Never throws.
   */
  async function fetchRanges(): Promise<void> {
    const request = ++latestListRequest
    loading.value = true
    try {
      const result = await listRanges()
      if (request !== latestListRequest) return
      ranges.value = result
      error.value = null
      checkedAt.value = new Date().toISOString()
      if (selectedId.value !== null) {
        if (result.some((entry) => entry.range_id === selectedId.value)) await fetchSelected()
        else clearSelection()
      }
    } catch (caught) {
      if (request !== latestListRequest) return
      ranges.value = []
      checkedAt.value = null
      clearSelection()
      error.value = errorMessage(caught, 'Something went wrong loading the ranges.')
    } finally {
      if (request === latestListRequest) loading.value = false
    }
  }

  /**
   * Select a range and load its details. The previous range's details and error are cleared right
   * away, so the panel never shows one range's data under another's ID. Never throws.
   */
  async function selectRange(rangeId: string): Promise<void> {
    selectedId.value = rangeId
    selected.value = null
    selectedError.value = null
    selectedNotFound.value = false
    await fetchSelected()
  }

  /**
   * Load the selected range (GET /api/ranges/{rangeId}) into selected. On a 404, selectedNotFound is
   * set. On any other failure, selectedError holds a message the panel can display. Never throws.
   */
  async function fetchSelected(): Promise<void> {
    const rangeId = selectedId.value
    if (rangeId === null) return
    const request = ++latestSelectedRequest
    selectedLoading.value = true
    try {
      const result = await getRange(rangeId)
      if (request !== latestSelectedRequest) return
      selected.value = result
      selectedError.value = null
      selectedNotFound.value = false
    } catch (caught) {
      if (request !== latestSelectedRequest) return
      selected.value = null
      selectedNotFound.value = caught instanceof ApiError && caught.status === 404
      selectedError.value = selectedNotFound.value
        ? null
        : errorMessage(caught, "Something went wrong loading the range's details.")
    } finally {
      if (request === latestSelectedRequest) selectedLoading.value = false
    }
  }

  /** Close the details panel, discarding any request still in progress. */
  function clearSelection(): void {
    latestSelectedRequest++
    selectedId.value = null
    selected.value = null
    selectedLoading.value = false
    selectedError.value = null
    selectedNotFound.value = false
  }

  /**
   * Load the AI planner's status (GET /api/ollama/status) into ollamaStatus. On failure, ollamaStatus
   * is cleared, ollamaError holds the API's message, and ollamaUnreachable says whether that's
   * because it couldn't connect. Never throws.
   */
  async function fetchOllamaStatus(): Promise<void> {
    const request = ++latestOllamaRequest
    ollamaLoading.value = true
    try {
      const result = await getOllamaStatus()
      if (request !== latestOllamaRequest) return
      ollamaStatus.value = result
      ollamaError.value = null
      ollamaUnreachable.value = false
    } catch (caught) {
      if (request !== latestOllamaRequest) return
      ollamaStatus.value = null
      ollamaError.value = errorMessage(caught, 'Something went wrong checking the AI planner.')
      ollamaUnreachable.value = caught instanceof ApiError && caught.status === 503
    } finally {
      if (request === latestOllamaRequest) ollamaLoading.value = false
    }
  }

  /**
   * Load the scenario counts (GET /api/scenarios/approval-counts) into approvalCounts. On failure,
   * approvalCounts is cleared and approvalCountsError holds a message. Never throws.
   */
  async function fetchApprovalCounts(): Promise<void> {
    const request = ++latestCountsRequest
    approvalCountsLoading.value = true
    try {
      const result = await getApprovalCounts()
      if (request !== latestCountsRequest) return
      approvalCounts.value = result
      approvalCountsError.value = null
    } catch (caught) {
      if (request !== latestCountsRequest) return
      approvalCounts.value = null
      approvalCountsError.value = errorMessage(caught, 'Something went wrong loading the scenario counts.')
    } finally {
      if (request === latestCountsRequest) approvalCountsLoading.value = false
    }
  }

  return {
    ranges,
    loading,
    error,
    checkedAt,
    selectedId,
    selected,
    selectedLoading,
    selectedError,
    selectedNotFound,
    ollamaStatus,
    ollamaLoading,
    ollamaError,
    ollamaUnreachable,
    approvalCounts,
    approvalCountsLoading,
    approvalCountsError,
    refresh,
    fetchRanges,
    selectRange,
    fetchSelected,
    clearSelection,
    fetchOllamaStatus,
    fetchApprovalCounts,
  }
})

/** The message to show for a failed request: the API's message, or a fallback. */
function errorMessage(caught: unknown, fallback: string): string {
  return caught instanceof ApiError ? caught.detail : fallback
}

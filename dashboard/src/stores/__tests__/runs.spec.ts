// Unit tests for the runs store (5.2.2), task 5.6.1. The API is a fake fetch (src/__tests__/fakeApi.ts)
// answering as the contract does, so these go through the real API client too.
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

import { fakeApi, settle, type FakeApi } from '@/__tests__/fakeApi'
import type { RunSummary } from '@/api/types'
import runsFixture from '@/mocks/fixtures/runs.json'
import { useRunsStore } from '@/stores/runs'

const RUNS = runsFixture as RunSummary[]
const LIST = ['GET', '/api/runs'] as const

let api: FakeApi

beforeEach(() => {
  setActivePinia(createPinia())
  api = fakeApi()
})

afterEach(() => {
  expect(api.unanswered).toEqual([])
})

describe('fetchRuns', () => {
  it('loads every run as the API lists it, newest first', async () => {
    api.reply(...LIST, { status: 200, json: RUNS })
    const store = useRunsStore()

    const loaded = store.fetchRuns()
    expect(store.loading).toBe(true)
    await loaded

    expect(store.runs).toEqual(RUNS)
    expect(store.error).toBeNull()
    expect(store.loading).toBe(false)
    expect(store.checkedAt).not.toBeNull()
    expect(api.calls).toEqual([{ method: 'GET', path: '/api/runs', body: undefined }])
  })

  it('loads an empty list when there are no runs, with no error', async () => {
    api.reply(...LIST, { status: 200, json: [] })
    const store = useRunsStore()

    await store.fetchRuns()

    expect(store.runs).toEqual([])
    expect(store.error).toBeNull()
  })

  it("shows the API's message when the database can't be reached (503), with no list", async () => {
    api.reply(...LIST, { status: 503, json: { detail: 'The database is not reachable.' } })
    const store = useRunsStore()

    await store.fetchRuns()

    expect(store.error).toBe('The database is not reachable.')
    expect(store.runs).toEqual([])
    expect(store.checkedAt).toBeNull()
    expect(store.loading).toBe(false)
  })

  it('says the backend is down when the proxy answers 502 without a body', async () => {
    api.reply(...LIST, { status: 502, text: '' })
    const store = useRunsStore()

    await store.fetchRuns()

    expect(store.error).toBe(
      'Could not reach the API server (502). Check that the backend is running (./run-backend.ps1 starts it).',
    )
  })

  it('says the backend is down when no answer arrives at all', async () => {
    api.reply(...LIST, 'no answer')
    const store = useRunsStore()

    await store.fetchRuns()

    expect(store.error).toBe(
      'Could not reach the API server. Check that the backend is running (./run-backend.ps1 starts it).',
    )
    expect(store.runs).toEqual([])
  })

  it('says so when the answer is not JSON', async () => {
    api.reply(...LIST, { status: 200, text: '<html>Not the API</html>' })
    const store = useRunsStore()

    await store.fetchRuns()

    expect(store.error).toBe('The API server returned a response that is not valid JSON.')
  })

  it('keeps the list in place while a refresh loads', async () => {
    api.reply(...LIST, { status: 200, json: RUNS })
    const store = useRunsStore()
    await store.fetchRuns()
    const release = api.hold(...LIST, { status: 200, json: RUNS.slice(1) })

    const refreshed = store.fetchRuns()
    await settle()
    expect(store.loading).toBe(true)
    expect(store.runs).toEqual(RUNS)

    await release()
    await refreshed
    expect(store.runs).toEqual(RUNS.slice(1))
    expect(store.loading).toBe(false)
  })

  it('clears the list when a refresh fails, so the page shows the error and no table', async () => {
    api.reply(...LIST, { status: 200, json: RUNS })
    const store = useRunsStore()
    await store.fetchRuns()
    api.reply(...LIST, { status: 503, json: { detail: 'The database is not reachable.' } })

    await store.fetchRuns()

    expect(store.runs).toEqual([])
    expect(store.error).toBe('The database is not reachable.')
  })

  it('clears the error when a later load succeeds', async () => {
    api.reply(...LIST, 'no answer')
    const store = useRunsStore()
    await store.fetchRuns()
    api.reply(...LIST, { status: 200, json: RUNS })

    await store.fetchRuns()

    expect(store.error).toBeNull()
    expect(store.runs).toEqual(RUNS)
  })

  it('ignores an older request that finishes after a newer one, and stays loading until the newer ends', async () => {
    const store = useRunsStore()
    const releaseOlder = api.hold(...LIST, { status: 200, json: RUNS })
    const releaseNewer = api.hold(...LIST, { status: 200, json: RUNS.slice(0, 2) })
    const older = store.fetchRuns()
    const newer = store.fetchRuns()

    await releaseOlder()
    await older
    expect(store.runs).toEqual([])
    expect(store.loading).toBe(true)

    await releaseNewer()
    await newer
    expect(store.runs).toEqual(RUNS.slice(0, 2))
    expect(store.loading).toBe(false)
  })

  it('ignores an older request that fails after a newer one succeeded', async () => {
    const store = useRunsStore()
    const releaseOlder = api.hold(...LIST, { status: 503, json: { detail: 'The database is not reachable.' } })
    api.reply(...LIST, { status: 200, json: RUNS })
    const older = store.fetchRuns()
    await store.fetchRuns()

    await releaseOlder()
    await older

    expect(store.runs).toEqual(RUNS)
    expect(store.error).toBeNull()
  })
})

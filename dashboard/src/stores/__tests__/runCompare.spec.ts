// Unit tests for the run comparison store (5.8.1, 5.8.2). The API is a fake fetch
// (src/__tests__/fakeApi.ts), so the requests go through the real client.
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

import { fakeApi, type FakeApi } from '@/__tests__/fakeApi'
import type { RunDetail, RunSummary } from '@/api/types'
import run0001 from '@/mocks/fixtures/runs/run-0001.json'
import { OTHER_RUNS_SHOWN, useRunCompareStore } from '@/stores/runCompare'

const RUN = run0001 as RunDetail

/** A run of scenario scn-a, numbered so the newest has the highest number. */
function runOf(number: number, scenarioId = 'scn-a'): RunDetail {
  return { ...RUN, run_id: `run-${String(number).padStart(4, '0')}`, scenario_id: scenarioId }
}

function summary(run: RunDetail): RunSummary {
  const { run_id, scenario_id, scenario_name, target_template, status, started_at, ended_at, duration_seconds } = run
  return { run_id, scenario_id, scenario_name, target_template, status, started_at, ended_at, duration_seconds }
}

let api: FakeApi

beforeEach(() => {
  setActivePinia(createPinia())
  api = fakeApi()
})

afterEach(() => {
  expect(api.unanswered).toEqual([])
})

describe('fetchRuns', () => {
  it('loads each run, and keeps them by ID', async () => {
    const first = runOf(1)
    const second = { ...runOf(2), environment_config: { profile: 'lab', replicas: '1' } }
    api.reply('GET', '/api/runs/run-0001', { status: 200, json: first })
    api.reply('GET', '/api/runs/run-0002', { status: 200, json: second })
    const store = useRunCompareStore()

    await store.fetchRuns(['run-0001', 'run-0002'])

    expect(store.runIds).toEqual(['run-0001', 'run-0002'])
    expect(store.runs).toEqual({ 'run-0001': first, 'run-0002': second })
    expect(store.failures).toEqual({})
    expect(store.checkedAt).not.toBeNull()
    expect(store.loading).toBe(false)
  })

  it("leaves out a run that can't be loaded and says why, and still loads the others", async () => {
    api.reply('GET', '/api/runs/run-0001', { status: 200, json: runOf(1) })
    api.reply('GET', '/api/runs/run-9999', { status: 404, json: { detail: 'Run run-9999 not found' } })
    api.reply('GET', '/api/runs/run-0003', { status: 503, json: { detail: 'The database is not reachable.' } })
    const store = useRunCompareStore()

    await store.fetchRuns(['run-0001', 'run-9999', 'run-0003'])

    expect(Object.keys(store.runs)).toEqual(['run-0001'])
    expect(store.failures).toEqual({
      'run-9999': 'There is no run run-9999.',
      'run-0003': "Run run-0003 couldn't be loaded. The database is not reachable.",
    })
  })

  it('keeps only the latest request when the runs change while one is loading', async () => {
    const release = api.hold('GET', '/api/runs/run-0001', { status: 200, json: runOf(1) })
    api.reply('GET', '/api/runs/run-0002', { status: 200, json: runOf(2) })
    api.reply('GET', '/api/runs/run-0003', { status: 200, json: runOf(3) })
    const store = useRunCompareStore()

    const first = store.fetchRuns(['run-0001', 'run-0002'])
    await store.fetchRuns(['run-0003', 'run-0002'])
    await release()
    await first

    expect(store.runIds).toEqual(['run-0003', 'run-0002'])
    expect(Object.keys(store.runs).sort()).toEqual(['run-0002', 'run-0003'])
  })
})

describe('fetchOtherRuns', () => {
  it("loads the scenario's other runs, newest first, not this one or another scenario's", async () => {
    const runs = [runOf(5), runOf(4, 'scn-b'), runOf(3), runOf(2), runOf(1)]
    api.reply('GET', '/api/runs', { status: 200, json: runs.map(summary) })
    for (const run of [runOf(5), runOf(2), runOf(1)]) {
      api.reply('GET', `/api/runs/${run.run_id}`, { status: 200, json: run })
    }
    const store = useRunCompareStore()

    await store.fetchOtherRuns('scn-a', 'run-0003')

    expect(store.otherRuns.map((run) => run.run_id)).toEqual(['run-0005', 'run-0002', 'run-0001'])
    expect(store.otherRunsError).toBeNull()
    expect(store.otherRunsLoading).toBe(false)
  })

  it(`offers only the newest ${OTHER_RUNS_SHOWN}`, async () => {
    const runs = Array.from({ length: OTHER_RUNS_SHOWN + 3 }, (_, index) => runOf(100 - index))
    api.reply('GET', '/api/runs', { status: 200, json: runs.map(summary) })
    for (const run of runs.slice(0, OTHER_RUNS_SHOWN)) {
      api.reply('GET', `/api/runs/${run.run_id}`, { status: 200, json: run })
    }
    const store = useRunCompareStore()

    await store.fetchOtherRuns('scn-a', 'run-0001')

    expect(store.otherRuns.map((run) => run.run_id)).toEqual(runs.slice(0, OTHER_RUNS_SHOWN).map((run) => run.run_id))
  })

  it("says why when the runs can't be listed", async () => {
    api.reply('GET', '/api/runs', { status: 503, json: { detail: 'The database is not reachable.' } })
    const store = useRunCompareStore()

    await store.fetchOtherRuns('scn-a', 'run-0001')

    expect(store.otherRuns).toEqual([])
    expect(store.otherRunsError).toBe('The database is not reachable.')
  })
})

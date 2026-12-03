// Unit tests for the scenario detail store's Try it (3.7): trying a draft on a temporary range, keeping the
// trial's results while that scenario is shown, and saying why when it wasn't tried. The API is a fake
// fetch (src/__tests__/fakeApi.ts), so these go through the real API client too.
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

import { fakeApi, type FakeApi } from '@/__tests__/fakeApi'
import type { SavedScenarioDetail, ScenarioTrial } from '@/api/types'
import scnA from '@/mocks/fixtures/scenarios/scn-a.json'
import scnD from '@/mocks/fixtures/scenarios/scn-d.json'
import { useScenarioDetailStore } from '@/stores/scenarioDetail'

const WAITING = scnD as SavedScenarioDetail
const ID = WAITING.scenario.scenario_id
const OTHER = scnA as SavedScenarioDetail

const TRIAL: ScenarioTrial = {
  scenario_id: ID,
  range_id: 'trial-20261201-194512-123456',
  passed: true,
  test_cases: [],
  error: null,
  cleanup_status: 'verified',
  cleanup_error: null,
}

let api: FakeApi

beforeEach(() => {
  setActivePinia(createPinia())
  api = fakeApi()
  api.reply('GET', `/api/scenarios/${ID}`, { status: 200, json: WAITING })
})

afterEach(() => {
  expect(api.unanswered).toEqual([])
})

describe('tryDraft', () => {
  it("keeps the trial's results, trying meanwhile", async () => {
    const store = useScenarioDetailStore()
    await store.fetchScenario(ID)
    const release = api.hold('POST', `/api/scenarios/${ID}/trial`, { status: 200, json: TRIAL })

    const trying = store.tryDraft(ID)
    expect(store.trying).toBe(true)
    await release()
    await trying

    expect(store.trying).toBe(false)
    expect(store.trial).toEqual(TRIAL)
    expect(store.trialError).toBeNull()
  })

  it('says why it was not tried, with no results, and reloads the scenario in case it was decided meanwhile', async () => {
    const store = useScenarioDetailStore()
    await store.fetchScenario(ID)
    api.reply('POST', `/api/scenarios/${ID}/trial`, {
      status: 409,
      json: { detail: `Scenario ${ID} is approved; only a draft waiting for approval can be tried` },
    })

    await store.tryDraft(ID)

    expect(store.trial).toBeNull()
    expect(store.trialError).toBe(`Scenario ${ID} is approved; only a draft waiting for approval can be tried`)
    expect(api.calls.filter((call) => call.method === 'GET')).toHaveLength(2)
  })

  it("forgets the last trial when another scenario opens", async () => {
    const store = useScenarioDetailStore()
    api.reply('GET', `/api/scenarios/${OTHER.scenario.scenario_id}`, { status: 200, json: OTHER })
    api.reply('POST', `/api/scenarios/${ID}/trial`, { status: 200, json: TRIAL })
    await store.fetchScenario(ID)
    await store.tryDraft(ID)

    await store.fetchScenario(OTHER.scenario.scenario_id)

    expect(store.trial).toBeNull()
    expect(store.trialError).toBeNull()
  })

  it('keeps nothing from a trial that ends after another scenario has opened', async () => {
    const store = useScenarioDetailStore()
    api.reply('GET', `/api/scenarios/${OTHER.scenario.scenario_id}`, { status: 200, json: OTHER })
    await store.fetchScenario(ID)
    const release = api.hold('POST', `/api/scenarios/${ID}/trial`, { status: 200, json: TRIAL })

    const trying = store.tryDraft(ID)
    await store.fetchScenario(OTHER.scenario.scenario_id)
    await release()
    await trying

    expect(store.trial).toBeNull()
  })
})

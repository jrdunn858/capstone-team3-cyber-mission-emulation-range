// Unit tests for the scenario form store (5.5.2): the examples to start from, and the target template
// list. The API is a fake fetch (src/__tests__/fakeApi.ts) answering as the contract does, so these go
// through the real API client too.
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

import { fakeApi, type FakeApi } from '@/__tests__/fakeApi'
import type { ExampleScenario, Scenario, ScenarioSchema } from '@/api/types'
import { emptyValue, sentValue } from '@/utils/scenarioFormat'
import { useScenarioFormStore } from '@/stores/scenarioForm'
import formatFile from '../../../../data/scenario.schema.json'
import minimalBaseline from '../../../../data/examples/valid/minimal-baseline.json'
import multiStepAudit from '../../../../data/examples/valid/multi-step-audit.json'

/** The format as GET /api/scenarios/schema serves it: its one template listed and chosen. */
const SERVED = structuredClone(formatFile) as ScenarioSchema
Object.assign(SERVED.properties!.target_template!, { enum: ['linux-basic'], default: 'linux-basic' })

const MINIMAL: ExampleScenario = { example_id: 'minimal-baseline', source: 'example_file', scenario: minimalBaseline as Scenario }
const AUDIT: ExampleScenario = { example_id: 'multi-step-audit', source: 'example_file', scenario: multiStepAudit as Scenario }

let api: FakeApi

beforeEach(() => {
  setActivePinia(createPinia())
  api = fakeApi()
})

afterEach(() => {
  expect(api.unanswered).toEqual([])
})

/** The store with the New scenario page loaded, the examples answering with `examples`. */
async function loaded(examples: ExampleScenario[] | 'fail' = [MINIMAL, AUDIT]) {
  api.reply('GET', '/api/scenarios/schema', { status: 200, json: SERVED })
  api.reply('GET', '/api/scenarios', { status: 200, json: [] })
  api.reply(
    'GET',
    '/api/scenarios/examples',
    examples === 'fail' ? { status: 500, json: { detail: 'Internal Server Error' } } : { status: 200, json: examples },
  )
  const store = useScenarioFormStore()
  await store.load()
  return store
}

describe('load', () => {
  it('loads the examples with the format, and starts with the only template chosen', async () => {
    const store = await loaded()

    expect(store.examples).toEqual([MINIMAL, AUDIT])
    expect(store.examplesError).toBeNull()
    expect(store.draft?.target_template).toBe('linux-basic')
    expect(store.changed).toBe(false)
    expect(store.startedFrom).toBeNull()
  })

  it("still starts the form when the examples can't be loaded", async () => {
    const store = await loaded('fail')

    expect(store.examples).toEqual([])
    expect(store.examplesError).toBe('Internal Server Error')
    expect(store.error).toBeNull()
    expect(store.draft).toEqual(emptyValue(SERVED, SERVED))
  })
})

describe('startFrom', () => {
  it('fills the form with the example, leaving its ID and name for the operator', async () => {
    const store = await loaded()

    store.startFrom(AUDIT)

    const { scenario_id: _id, scenario_name: _name, ...rest } = multiStepAudit
    expect(store.draft?.scenario_id).toBe('')
    expect(store.draft?.scenario_name).toBe('')
    expect(store.draft?.environment_config).toEqual([
      { name: 'profile', value: 'lab' },
      { name: 'audit_logging', value: 'enabled' },
    ])
    // Everything else is sent as the example has it.
    expect(sentValue(SERVED, SERVED, store.draft, true)).toEqual({ ...rest, scenario_id: '', scenario_name: '' })
    expect(store.startedFrom).toEqual(AUDIT)
    // Only the ID and name are left to fill in.
    expect(store.problems.map((problem) => problem.field)).toEqual(['scenario_id', 'scenario_name'])
  })

  it('counts as not changed until the operator types something', async () => {
    const store = await loaded()
    store.startFrom(MINIMAL)
    expect(store.changed).toBe(false)

    store.draft!.description = 'My own description'

    expect(store.changed).toBe(true)
  })

  it('forgets what the form said about the scenario before', async () => {
    const store = await loaded()
    store.visit('scenario_id')
    store.showAll = true

    store.startFrom(MINIMAL)

    expect(store.visited.size).toBe(0)
    expect(store.showAll).toBe(false)
  })

  it('empties the form again once the scenario is saved', async () => {
    const store = await loaded()
    store.startFrom(MINIMAL)
    store.draft!.scenario_id = 'scn-my-check'
    store.draft!.scenario_name = 'My check'
    api.reply('POST', '/api/scenarios', {
      status: 201,
      json: { scenario_id: 'scn-my-check', scenario_name: 'My check', approval_status: 'approved' },
    })

    expect(await store.save()).toBe('scn-my-check')

    expect(api.calls.find((call) => call.method === 'POST')?.body).toEqual({
      ...minimalBaseline,
      scenario_id: 'scn-my-check',
      scenario_name: 'My check',
    })
    expect(store.draft).toEqual(emptyValue(SERVED, SERVED))
    expect(store.startedFrom).toBeNull()
    expect(store.changed).toBe(false)
  })
})

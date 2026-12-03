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
import aiCatalog from '../../../../data/ai/approved-templates.json'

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

/** The AI catalog's templates as GET /api/scenarios/examples answers them, with their goals. */
const [OS_CHECK, WORKDIR] = aiCatalog.templates.map(
  (template): ExampleScenario => ({
    example_id: template.template_id,
    source: 'ai_template',
    scenario: template.scenario as Scenario,
    supported_goals: template.supported_goals,
  }),
)
const GOAL = OS_CHECK!.supported_goals![1]!

/** POST /api/scenarios/drafts's answer: OS_CHECK's scenario, saved under -2 since the template's ID was taken. */
const DRAFT = {
  scenario_id: 'scn-linux-basic-os-check-2',
  scenario_name: 'Linux target operating system check (2)',
  approval_status: 'pending_approval',
  mode: 'template',
  template_id: 'linux-basic-os-check',
  model: 'llama3.2:3b',
}

describe('Draft with AI', () => {
  it("offers each AI template's goals under its scenario's name, and nothing for an example file", async () => {
    const store = await loaded([MINIMAL, OS_CHECK!, { ...WORKDIR!, supported_goals: [] }])

    expect(store.goalGroups).toEqual([{ label: OS_CHECK!.scenario.scenario_name, goals: OS_CHECK!.supported_goals }])
  })

  it('sends the goal, and answers with the draft, drafting meanwhile and leaving the form as it was', async () => {
    const store = await loaded([OS_CHECK!])
    store.draft!.description = 'My own words'
    const typed = JSON.stringify(store.draft)
    const release = api.hold('POST', '/api/scenarios/drafts', { status: 201, json: DRAFT })

    const drafting = store.draftWithAi(GOAL)
    expect(store.drafting).toBe(true)
    await release()

    expect(await drafting).toBe(DRAFT.scenario_id)
    expect(store.drafting).toBe(false)
    expect(store.draftError).toBeNull()
    expect(api.calls.at(-1)).toEqual({
      method: 'POST',
      path: '/api/scenarios/drafts',
      body: { goal: GOAL, mode: 'template' },
    })
    expect(JSON.stringify(store.draft)).toBe(typed)
    // The form's "already used" checks know the draft's ID and name now.
    expect(store.savedIds?.has(DRAFT.scenario_id)).toBe(true)
    expect(store.savedNames?.get(DRAFT.scenario_name)).toBe(DRAFT.scenario_id)
  })

  it('sends the mode with the goal when the AI is to write the draft (3.7)', async () => {
    const store = await loaded([OS_CHECK!])
    const written = { ...DRAFT, scenario_id: 'scn-lab-hostname-check', mode: 'write', template_id: null }
    api.reply('POST', '/api/scenarios/drafts', { status: 201, json: written })

    expect(await store.draftWithAi('Check the lab hostname', 'write')).toBe('scn-lab-hostname-check')

    expect(api.calls.at(-1)?.body).toEqual({ goal: 'Check the lab hostname', mode: 'write' })
    expect(store.savedIds?.has('scn-lab-hostname-check')).toBe(true)
  })

  // What the API says, what the page says instead, and whether the API's words are kept as the detail.
  it.each([
    [
      502,
      'Scenario validation failed (1 error(s)): <root>: Additional properties are not allowed.',
      "No draft was saved: the AI's answer couldn't be used. Select Draft with AI again; a second try usually " +
        'works. If it keeps failing, the System page shows whether the AI is set up.',
      true,
    ],
    [
      504,
      'Ollama took too long to generate a response. Try a shorter prompt or increase OCMER_OLLAMA_GENERATION_TIMEOUT_SECONDS.',
      'No draft was saved: the AI took too long to answer. Try again.',
      true,
    ],
    [
      503,
      'Could not reach Ollama. Start the Ollama service and check OCMER_OLLAMA_BASE_URL.',
      "No draft was saved: the AI isn't running. Start Ollama on this computer, then try again. The System " +
        "page shows whether it's running, and where to get it.",
      true,
    ],
    // The API's own words are plain enough for these, so they are the message.
    [503, 'The database is not reachable.', 'No draft was saved. The database is not reachable.', false],
    [
      422,
      'The goal is not supported by the available scenario templates.',
      'No draft was saved. The goal is not supported by the available scenario templates.',
      false,
    ],
  ])('says why no draft was saved after a %i (%s)', async (status, detail, message, keepsDetail) => {
    const store = await loaded([OS_CHECK!])
    api.reply('POST', '/api/scenarios/drafts', { status, json: { detail } })

    expect(await store.draftWithAi(GOAL)).toBeNull()

    expect(store.draftError).toBe(message)
    expect(store.draftErrorDetail).toBe(keepsDetail ? detail : null)
    expect(store.drafting).toBe(false)
  })

  it("says the backend isn't answering, not that the AI's answer was bad, when a proxy answers 502 for it", async () => {
    const store = await loaded([OS_CHECK!])
    api.reply('POST', '/api/scenarios/drafts', { status: 502, text: '<html>Bad Gateway</html>' })

    expect(await store.draftWithAi(GOAL)).toBeNull()

    expect(store.draftError).toBe(
      "No draft was saved. OCMER's server (the backend) isn't answering. Start it with ./run-backend.ps1, then try again.",
    )
    expect(store.draftErrorDetail).toBeNull()
  })

  it('clears the last reason when drafting again', async () => {
    const store = await loaded([OS_CHECK!])
    api.reply('POST', '/api/scenarios/drafts', 'no answer')
    await store.draftWithAi(GOAL)
    expect(store.draftError).toMatch(/^No draft was saved\. OCMER's server \(the backend\) isn't answering\./)
    const release = api.hold('POST', '/api/scenarios/drafts', { status: 201, json: DRAFT })

    const drafting = store.draftWithAi(GOAL)
    expect(store.draftError).toBeNull()
    await release()
    expect(await drafting).toBe(DRAFT.scenario_id)
  })
})

describe('startFrom', () => {
  it('fills the form with the example, leaving its ID and name for the operator', async () => {
    const store = await loaded()

    store.startFrom(AUDIT)

    const { scenario_id: _id, scenario_name: _name, ...rest } = multiStepAudit
    expect(store.draft?.scenario_id).toBe('')
    expect(store.draft?.scenario_name).toBe('')
    // The profile the format names is a field of its own (2.6.1), and the other setting a row. The
    // audit has no tool image (2.6.2), so that field starts empty.
    expect(store.draft?.environment_config).toEqual({
      named: { profile: 'lab', replicas: null, tool_image: '' },
      rows: [{ name: 'audit_logging', value: 'enabled' }],
    })
    // Everything else is sent as the example has it, steps included.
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

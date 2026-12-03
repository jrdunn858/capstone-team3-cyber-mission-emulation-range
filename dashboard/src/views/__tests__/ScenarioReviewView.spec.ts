// Unit tests for the review page's parts for AI drafts (3.7): the warning on a draft the AI wrote, the
// box its reviewer ticks before Approve, and Try it with its results. The page is mounted with the real
// store and the API as a fake fetch (src/__tests__/fakeApi.ts).
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { enableAutoUnmount, flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import PrimeVue from 'primevue/config'
import { createMemoryHistory, createRouter } from 'vue-router'

import { fakeApi, type FakeApi } from '@/__tests__/fakeApi'
import type { SavedScenarioDetail, ScenarioTrial } from '@/api/types'
import ScenarioReviewView from '@/views/ScenarioReviewView.vue'
import scnD from '@/mocks/fixtures/scenarios/scn-d.json'

const WAITING = scnD as SavedScenarioDetail
const ID = WAITING.scenario.scenario_id

const WRITTEN: SavedScenarioDetail = {
  ...structuredClone(WAITING),
  ai: { mode: 'write', goal: 'Check the lab profile', model: 'llama3.2:3b', template_id: null, flags: [] },
}

const COPIED: SavedScenarioDetail = {
  ...structuredClone(WAITING),
  ai: { mode: 'template', goal: 'Check the OS', model: 'llama3.2:3b', template_id: 'linux-basic-os-check', flags: [] },
}

const TRIAL: ScenarioTrial = {
  scenario_id: ID,
  range_id: 'trial-20261201-194512-123456',
  passed: true,
  test_cases: WAITING.scenario.test_cases.map((testCase) => ({
    test_case_id: testCase.test_case_id,
    action: testCase.action,
    expected_outcome: testCase.expected_outcome,
    actual_outcome: 'Passed: ended with exit code 0, as expected (0.2 s).',
    result: 'pass',
    duration_seconds: 0.2,
  })),
  error: null,
  cleanup_status: 'verified',
  cleanup_error: null,
}

enableAutoUnmount(afterEach)

let api: FakeApi
let pinia: Pinia

beforeEach(() => {
  pinia = createPinia()
  setActivePinia(pinia)
  api = fakeApi()
})

afterEach(() => {
  expect(api.unanswered).toEqual([])
})

/** The review page for the scenario, as GET /api/scenarios/{id} answers with detail. */
async function page(detail: SavedScenarioDetail) {
  api.reply('GET', `/api/scenarios/${ID}`, { status: 200, json: detail })
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/scenarios/:scenarioId/review', name: 'scenario-review', component: { template: '<p>Review</p>' } },
      { path: '/scenarios/:scenarioId', name: 'scenario-detail', component: { template: '<p>Scenario</p>' } },
      { path: '/scenarios', name: 'scenarios', component: { template: '<p>Scenarios</p>' } },
    ],
  })
  await router.push(`/scenarios/${ID}/review`)
  const wrapper = mount(ScenarioReviewView, {
    props: { scenarioId: ID },
    global: { plugins: [pinia, router, [PrimeVue, { theme: 'none' }]], stubs: { teleport: true } },
    attachTo: document.body,
  })
  await flushPromises()
  return wrapper
}

const button = (wrapper: VueWrapper, label: string) => wrapper.findAll('button').find((found) => found.text() === label)

describe('a draft the AI wrote', () => {
  it('says nobody has read its commands, and Approve waits until the reviewer ticks that they have', async () => {
    const wrapper = await page(WRITTEN)

    expect(wrapper.find('.written').text()).toContain('The AI wrote these commands itself, and nothing has run them yet.')
    expect(button(wrapper, 'Approve')!.attributes('disabled')).toBeDefined()
    expect(button(wrapper, 'Reject')!.attributes('disabled')).toBeUndefined()

    await wrapper.find('input#read-every-command').setValue(true)

    expect(button(wrapper, 'Approve')!.attributes('disabled')).toBeUndefined()
  })

  it('sends Approve only once the box is ticked', async () => {
    const wrapper = await page(WRITTEN)
    api.reply('POST', `/api/scenarios/${ID}/approve`, {
      status: 200,
      json: { ...WAITING.approval, approval_status: 'approved', decided_by: 'operator', decided_at: '2026-12-01T20:00:00Z' },
    })

    await button(wrapper, 'Approve')!.trigger('click')
    await flushPromises()
    expect(api.calls.filter((call) => call.method === 'POST')).toEqual([])

    await wrapper.find('input#read-every-command').setValue(true)
    await button(wrapper, 'Approve')!.trigger('click')
    await flushPromises()
    expect(api.calls.filter((call) => call.method === 'POST').map((call) => call.path)).toEqual([
      `/api/scenarios/${ID}/approve`,
    ])
  })
})

describe('a draft copied from a template', () => {
  it('has no box to tick, and Approve takes one click as before', async () => {
    const wrapper = await page(COPIED)

    expect(wrapper.find('.written').exists()).toBe(false)
    expect(wrapper.find('input#read-every-command').exists()).toBe(false)
    expect(button(wrapper, 'Approve')!.attributes('disabled')).toBeUndefined()
  })
})

describe('Try it', () => {
  it("shows each test case's result from the temporary range, and saves nothing", async () => {
    const wrapper = await page(WRITTEN)
    const release = api.hold('POST', `/api/scenarios/${ID}/trial`, { status: 200, json: TRIAL })

    await button(wrapper, 'Try it')!.trigger('click')
    await flushPromises()
    expect(wrapper.find('.trial [role="status"]').text()).toBe('Trying it… this can take a couple of minutes.')
    await release()
    await flushPromises()

    expect(wrapper.find('.trial').text()).toContain('Every test case passed on the temporary range.')
    expect(wrapper.find('.trial .results h2').text()).toBe('Trial results')
    expect(wrapper.findAll('.trial tbody tr')).toHaveLength(TRIAL.test_cases.length)
    expect(wrapper.find('.trial [role="status"]').text()).toBe('')
    // Trying isn't deciding: the draft still waits for a person.
    expect(button(wrapper, 'Approve')).toBeDefined()
  })

  it('says when not every test case passed, and when the range was left behind', async () => {
    const wrapper = await page(WRITTEN)
    const failed = structuredClone(TRIAL)
    failed.passed = false
    failed.test_cases[0]!.result = 'fail'
    failed.cleanup_status = 'failed'
    failed.cleanup_error = 'Left behind: ocmer-trial-x-linux-target-1.'
    api.reply('POST', `/api/scenarios/${ID}/trial`, { status: 200, json: failed })

    await button(wrapper, 'Try it')!.trigger('click')
    await flushPromises()

    const text = wrapper.find('.trial').text()
    expect(text).toContain('Not every test case passed. See what each one observed below.')
    expect(text).toContain(
      `The temporary range ${TRIAL.range_id} wasn't fully removed. Left behind: ocmer-trial-x-linux-target-1.`,
    )
  })

  it('says why the draft was not tried', async () => {
    const wrapper = await page(WRITTEN)
    api.reply('POST', `/api/scenarios/${ID}/trial`, {
      status: 409,
      json: { detail: "Another draft is being tried. Try again when it's finished." },
    })

    await button(wrapper, 'Try it')!.trigger('click')
    await flushPromises()

    expect(wrapper.find('.trial').text()).toContain(
      "The draft wasn't tried. Another draft is being tried. Try again when it's finished.",
    )
    expect(wrapper.find('.trial .results').exists()).toBe(false)
  })
})

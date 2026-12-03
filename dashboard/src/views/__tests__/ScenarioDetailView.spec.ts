// Unit tests for a scenario's page starting runs (5.5.4): Run, and Run with… with one settings (5.8.3)
// or several to compare (5.8.4), on the target templates the scenario format lists (1.8.1). The page is
// mounted with the real store and router, and the API is a fake fetch (src/__tests__/fakeApi.ts).
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { enableAutoUnmount, flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import PrimeVue from 'primevue/config'
import InputNumber from 'primevue/inputnumber'
import Select from 'primevue/select'
import { createMemoryHistory, createRouter, type Router } from 'vue-router'

import { fakeApi, settle, type FakeApi } from '@/__tests__/fakeApi'
import type { RunSummary, SavedScenarioDetail, ScenarioSchema } from '@/api/types'
import scnA from '@/mocks/fixtures/scenarios/scn-a.json'
import scnD from '@/mocks/fixtures/scenarios/scn-d.json'
import ScenarioDetailView from '@/views/ScenarioDetailView.vue'

const APPROVED = scnA as SavedScenarioDetail
const WAITING = scnD as SavedScenarioDetail
const RUNS = '/api/scenarios/scn-a/runs'
const COMPARE = '/api/scenarios/scn-a/runs/compare'
const FORMAT = '/api/scenarios/schema'
/** The scenario format as the API serves it, with the target templates listed (only what Run with… reads). */
const FORMAT_WITH_TEMPLATES: ScenarioSchema = {
  type: 'object',
  properties: { target_template: { type: 'string', enum: ['linux-basic', 'linux-ssh'] } },
}

function pending(runId: string, targetTemplate = APPROVED.scenario.target_template): RunSummary {
  return {
    run_id: runId,
    scenario_id: 'scn-a',
    scenario_name: APPROVED.scenario.scenario_name,
    target_template: targetTemplate,
    status: 'pending',
    started_at: null,
    ended_at: null,
    duration_seconds: null,
  }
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

async function page(detail: SavedScenarioDetail = APPROVED): Promise<{ wrapper: VueWrapper; router: Router }> {
  const scenarioId = detail.scenario.scenario_id
  api.reply('GET', `/api/scenarios/${scenarioId}`, { status: 200, json: detail })
  api.reply('GET', FORMAT, { status: 200, json: FORMAT_WITH_TEMPLATES })
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/scenarios', name: 'scenarios', component: { template: '<p>Scenarios</p>' } },
      { path: '/scenarios/:scenarioId', name: 'scenario-detail', component: ScenarioDetailView, props: true },
      { path: '/scenarios/:scenarioId/review', name: 'scenario-review', component: { template: '<p>Review</p>' } },
      { path: '/runs/compare', name: 'run-compare', component: { template: '<p>Compare</p>' } },
      { path: '/runs/:runId', name: 'run-detail', component: { template: '<p>Run</p>' } },
    ],
  })
  await router.push(`/scenarios/${scenarioId}`)
  const App = { template: '<RouterView />' }
  const wrapper = mount(App, {
    global: { plugins: [pinia, router, [PrimeVue, { theme: 'none' }]], stubs: { teleport: true } },
    attachTo: document.body,
  })
  await settle()
  await flushPromises()
  return { wrapper, router }
}

const button = (wrapper: VueWrapper, label: string) => wrapper.findAll('button').find((found) => found.text() === label)

/** A button in Run with…'s dialog, which has a Run of its own besides the page's. */
const dialogButton = (wrapper: VueWrapper, label: string) =>
  wrapper
    .find('[role="dialog"]')
    .findAll('button')
    .find((found) => found.text() === label)

async function click(wrapper: VueWrapper, label: string) {
  await button(wrapper, label)!.trigger('click')
  await settle()
  await flushPromises()
}

async function clickInDialog(wrapper: VueWrapper, label: string) {
  await dialogButton(wrapper, label)!.trigger('click')
  await settle()
  await flushPromises()
}

/** One row's choice in Run with…: its target template or profile. */
const choice = (wrapper: VueWrapper, kind: 'template' | 'profile', row = 0) =>
  wrapper.findAllComponents(Select).find((select) => select.props('inputId') === `run-with-${kind}-${row}`)!

async function choose(wrapper: VueWrapper, kind: 'template' | 'profile', value: string, row = 0) {
  choice(wrapper, kind, row).vm.$emit('update:modelValue', value)
  await flushPromises()
}

const formatLoads = () => api.calls.filter((call) => call.method === 'GET' && call.path === FORMAT).length

describe('ScenarioDetailView: starting runs', () => {
  it("runs the scenario with its own settings and opens the run", async () => {
    const { wrapper, router } = await page()
    api.reply('POST', RUNS, { status: 201, json: pending('run-0101') })

    await click(wrapper, 'Run')

    expect(api.calls.at(-1)).toEqual({ method: 'POST', path: RUNS, body: undefined })
    expect(router.currentRoute.value.fullPath).toBe('/runs/run-0101')
    // The target templates are only for Run with….
    expect(formatLoads()).toBe(0)
  })

  it('runs it with other settings from Run with…, and opens the run', async () => {
    const { wrapper, router } = await page()
    api.reply('POST', RUNS, { status: 201, json: pending('run-0102') })

    await click(wrapper, 'Run with…')
    await choose(wrapper, 'profile', 'lab')
    wrapper.findComponent(InputNumber).vm.$emit('update:modelValue', 2)
    await flushPromises()
    await clickInDialog(wrapper, 'Run')

    expect(api.calls.at(-1)).toEqual({
      method: 'POST',
      path: RUNS,
      body: { target_template: 'linux-basic', profile: 'lab', replicas: 2 },
    })
    expect(router.currentRoute.value.fullPath).toBe('/runs/run-0102')
  })

  it('offers the target templates the scenario format lists, and runs it on another one', async () => {
    const { wrapper, router } = await page()
    api.reply('POST', RUNS, { status: 201, json: pending('run-0105', 'linux-ssh') })

    await click(wrapper, 'Run with…')

    expect(formatLoads()).toBe(1)
    expect(choice(wrapper, 'template').props('options')).toEqual(['linux-basic', 'linux-ssh'])
    await choose(wrapper, 'template', 'linux-ssh')
    await clickInDialog(wrapper, 'Run')

    expect(api.calls.at(-1)).toEqual({
      method: 'POST',
      path: RUNS,
      body: { target_template: 'linux-ssh', profile: 'baseline', replicas: 1 },
    })
    expect(router.currentRoute.value.fullPath).toBe('/runs/run-0105')
  })

  it('runs it with each of several settings, and opens their comparison', async () => {
    const { wrapper, router } = await page()
    api.reply('POST', COMPARE, { status: 201, json: { runs: [pending('run-0103'), pending('run-0104')] } })

    await click(wrapper, 'Run with…')
    await clickInDialog(wrapper, 'Add settings')
    await clickInDialog(wrapper, 'Run each and compare')

    expect(api.calls.at(-1)).toEqual({
      method: 'POST',
      path: COMPARE,
      body: {
        settings: [
          { target_template: 'linux-basic', profile: 'baseline', replicas: 1 },
          { target_template: 'linux-basic', profile: 'lab', replicas: 1 },
        ],
      },
    })
    expect(router.currentRoute.value.name).toBe('run-compare')
    expect(router.currentRoute.value.query).toEqual({ runs: 'run-0103,run-0104' })
  })

  it('compares it on linux-basic and on linux-ssh', async () => {
    const { wrapper, router } = await page()
    api.reply('POST', COMPARE, { status: 201, json: { runs: [pending('run-0106'), pending('run-0107', 'linux-ssh')] } })

    await click(wrapper, 'Run with…')
    await clickInDialog(wrapper, 'Add settings')
    await choose(wrapper, 'template', 'linux-ssh', 1)
    await choose(wrapper, 'profile', 'baseline', 1)
    await clickInDialog(wrapper, 'Run each and compare')

    expect(api.calls.at(-1)?.body).toEqual({
      settings: [
        { target_template: 'linux-basic', profile: 'baseline', replicas: 1 },
        { target_template: 'linux-ssh', profile: 'baseline', replicas: 1 },
      ],
    })
    expect(router.currentRoute.value.query).toEqual({ runs: 'run-0106,run-0107' })
  })

  it('loads the target templates again each time Run with… opens', async () => {
    const { wrapper } = await page()

    await click(wrapper, 'Run with…')
    await clickInDialog(wrapper, 'Cancel')
    await click(wrapper, 'Run with…')

    expect(formatLoads()).toBe(2)
  })

  it("offers only the scenario's own target template, and says why, when the format can't be loaded", async () => {
    const { wrapper } = await page()
    const reason = "The scenario format on the server can't be read"
    api.reply('GET', FORMAT, { status: 500, json: { detail: reason } })
    api.reply('POST', RUNS, { status: 201, json: pending('run-0108') })

    await click(wrapper, 'Run with…')

    expect(wrapper.find('[role="dialog"]').text()).toContain(
      `Only the scenario's own target template can be chosen: the others couldn't be loaded. ${reason}`,
    )
    expect(choice(wrapper, 'template').props('options')).toEqual(['linux-basic'])
    // It can still run with another profile or number of targets.
    await choose(wrapper, 'profile', 'lab')
    await clickInDialog(wrapper, 'Run')
    expect(api.calls.at(-1)?.body).toEqual({ target_template: 'linux-basic', profile: 'lab', replicas: 1 })
  })

  it("keeps Run with… open with the API's reason when the runs can't be started", async () => {
    const { wrapper, router } = await page()
    const reason =
      'Settings 1 and 2 give the same environment (linux-basic, the default profile with 1 target), so nothing was ' +
      'run. Choose settings that differ.'
    api.reply('POST', COMPARE, { status: 422, json: { detail: reason } })

    await click(wrapper, 'Run with…')
    await clickInDialog(wrapper, 'Add settings')
    await clickInDialog(wrapper, 'Run each and compare')

    expect(router.currentRoute.value.fullPath).toBe('/scenarios/scn-a')
    expect(wrapper.find('[role="dialog"]').text()).toContain(`The runs weren't started. ${reason}`)
    // Shown once, in the dialog, not under the title too.
    expect(wrapper.text().split(reason)).toHaveLength(2)
  })

  it('offers Run with… only for an approved scenario', async () => {
    const { wrapper } = await page(WAITING)

    expect(button(wrapper, 'Run with…')).toBeUndefined()
    expect(button(wrapper, 'Review')).toBeDefined()
  })
})

describe('ScenarioDetailView: test cases without steps', () => {
  const STEP = { action_type: 'CLI_COMMAND' as const, command: 'cat /etc/os-release', expected_exit_code: 0 }

  /** The approved scenario with steps on its first `count` test cases, and none on the rest. */
  function withStepsOn(count: number): SavedScenarioDetail {
    const detail = structuredClone(APPROVED)
    detail.scenario.test_cases.forEach((testCase, index) => {
      if (index < count) testCase.steps = [STEP]
      else delete testCase.steps
    })
    return detail
  }

  const warning = (wrapper: VueWrapper) => wrapper.find('.no-steps-warning')

  it('says under Run that a run checks nothing and ends as Failed when no test case has steps', async () => {
    const { wrapper } = await page(withStepsOn(0))

    expect(warning(wrapper).text()).toBe(
      'None of the 5 test cases has steps (the commands a run carries out), so a run checks nothing and ends as Failed.',
    )
    // It's a warning, not a refusal: the scenario can still be run.
    expect(button(wrapper, 'Run')!.attributes('disabled')).toBeUndefined()
  })

  it('says how many test cases have none when only some do', async () => {
    const { wrapper } = await page(withStepsOn(3))

    expect(warning(wrapper).text()).toBe(
      '2 of 5 test cases have no steps (the commands a run carries out). A run records them as not run, and ends as Failed.',
    )
  })

  it('says nothing when every test case has steps', async () => {
    const { wrapper } = await page(withStepsOn(5))

    expect(warning(wrapper).exists()).toBe(false)
  })

  it("says nothing for a scenario that can't be run yet", async () => {
    // One of the draft's two test cases has no steps; its row in the test cases says so.
    const { wrapper } = await page(WAITING)

    expect(warning(wrapper).exists()).toBe(false)
  })
})

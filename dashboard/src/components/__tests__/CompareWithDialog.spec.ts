// Unit tests for Compare with… on a run's page (5.8.2): choosing other runs of the same scenario to
// compare with it. The API is a fake fetch (src/__tests__/fakeApi.ts).
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { enableAutoUnmount, flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import PrimeVue from 'primevue/config'
import { createMemoryHistory, createRouter, type Router } from 'vue-router'

import { fakeApi, settle, type FakeApi } from '@/__tests__/fakeApi'
import type { RunDetail, RunSummary } from '@/api/types'
import CompareWithDialog from '@/components/CompareWithDialog.vue'
import run0001 from '@/mocks/fixtures/runs/run-0001.json'

const THIS: RunDetail = { ...(run0001 as RunDetail), run_id: 'run-this', environment_config: { profile: 'baseline', replicas: '1' } }

function other(runId: string, profile = 'lab', scenarioId = THIS.scenario_id): RunDetail {
  return { ...THIS, run_id: runId, scenario_id: scenarioId, environment_config: { profile, replicas: '2' } }
}

function summary(run: RunDetail): RunSummary {
  const { run_id, scenario_id, scenario_name, target_template, status, started_at, ended_at, duration_seconds } = run
  return { run_id, scenario_id, scenario_name, target_template, status, started_at, ended_at, duration_seconds }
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

/** The dialog, open on THIS run, with the API listing these runs (newest first). */
async function open(runs: RunDetail[]): Promise<{ wrapper: VueWrapper; router: Router }> {
  api.reply('GET', '/api/runs', { status: 200, json: runs.map(summary) })
  for (const run of runs) {
    if (run.run_id !== THIS.run_id && run.scenario_id === THIS.scenario_id) {
      api.reply('GET', `/api/runs/${run.run_id}`, { status: 200, json: run })
    }
  }
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/runs/compare', name: 'run-compare', component: { template: '<p>Compare</p>' } },
      { path: '/runs/:runId', name: 'run-detail', component: { template: '<p>Run</p>' } },
      { path: '/scenarios/:scenarioId', name: 'scenario-detail', component: { template: '<p>Scenario</p>' } },
    ],
  })
  await router.push('/runs/run-this')
  const wrapper = mount(CompareWithDialog, {
    props: { visible: true, run: THIS },
    global: { plugins: [pinia, router, [PrimeVue, { theme: 'none' }]], stubs: { teleport: true } },
    attachTo: document.body,
  })
  await settle()
  await flushPromises()
  return { wrapper, router }
}

const listed = (wrapper: VueWrapper) => wrapper.findAll('.run-id').map((found) => found.text())

const compareButton = (wrapper: VueWrapper) => wrapper.findAll('button').find((found) => found.text() === 'Compare')!

describe('CompareWithDialog', () => {
  it("lists the scenario's other runs with their target template and settings, not this run or another scenario's", async () => {
    const ssh = { ...other('run-ssh'), target_template: 'linux-ssh' }
    const { wrapper } = await open([ssh, other('run-newer'), other('run-elsewhere', 'lab', 'scn-other'), THIS, other('run-older', 'baseline')])

    expect(listed(wrapper)).toEqual(['run-ssh', 'run-newer', 'run-older'])
    const details = wrapper.findAll('.run .details').map((found) => found.text())
    expect(details[0]).toContain('linux-ssh, lab profile, 2 targets')
    expect(details[1]).toContain('linux-basic, lab profile, 2 targets')
    expect(wrapper.text()).toContain('This run is linux-basic, baseline profile, 1 target.')
  })

  it('opens the comparison with this run and the ones chosen', async () => {
    const { wrapper, router } = await open([other('run-newer'), THIS, other('run-older', 'baseline')])
    expect(compareButton(wrapper).attributes('disabled')).toBeDefined()

    await wrapper.find('input#compare-run-older').setValue(true)
    await compareButton(wrapper).trigger('click')
    await flushPromises()

    expect(router.currentRoute.value.name).toBe('run-compare')
    expect(router.currentRoute.value.query).toEqual({ runs: 'run-this,run-older' })
    expect(wrapper.emitted('update:visible')).toEqual([[false]])
  })

  it('lets no more than three others be chosen', async () => {
    const { wrapper } = await open([THIS, ...['a', 'b', 'c', 'd'].map((letter) => other(`run-${letter}`))])

    for (const letter of ['a', 'b', 'c']) await wrapper.find(`input#compare-run-${letter}`).setValue(true)

    expect(wrapper.find('input#compare-run-d').attributes('disabled')).toBeDefined()
  })

  it('says when the scenario has no other runs yet', async () => {
    const { wrapper } = await open([THIS])

    expect(wrapper.text()).toContain('This scenario has no other runs yet.')
    expect(wrapper.find('.runs').exists()).toBe(false)
  })
})

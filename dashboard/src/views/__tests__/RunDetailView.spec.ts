// Unit tests for the run page (5.3.4): what it says while a run hasn't ended. The page doesn't update by
// itself yet, so without a word a new run looks stuck at Pending. The page is mounted with the real
// store and router at /runs/:runId, and the API is a fake fetch (src/__tests__/fakeApi.ts).
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { enableAutoUnmount, flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import PrimeVue from 'primevue/config'
import { createMemoryHistory, createRouter } from 'vue-router'

import { fakeApi, settle, type FakeApi } from '@/__tests__/fakeApi'
import type { RunDetail } from '@/api/types'
import RunDetailView from '@/views/RunDetailView.vue'

const REFRESH_HINT = "This run hasn't ended yet. Refresh to see results as they come in."

/** A run that's being carried out, with any fields changed. */
function run(fields: Partial<RunDetail> = {}): RunDetail {
  return {
    run_id: 'run-1',
    scenario_id: 'scn-audit',
    scenario_name: 'Target audit',
    target_template: 'linux-basic',
    status: 'running',
    started_at: '2026-12-01T21:13:08Z',
    ended_at: null,
    duration_seconds: 4,
    environment_config: { profile: 'baseline', replicas: '1' },
    peak_cpu_percent: null,
    peak_memory_mb: null,
    cleanup_status: null,
    cleanup_error: null,
    killed_by: null,
    killed_at: null,
    kill_reason: null,
    error_reason: null,
    test_cases: [
      {
        test_case_id: 'tc-os',
        action: 'Read the operating system.',
        expected_outcome: 'It is Ubuntu 24.04.',
        actual_outcome: null,
        result: 'pending',
        duration_seconds: null,
        steps: null,
      },
    ],
    ...fields,
  }
}

/** The same run once it has ended with this status. */
function ended(status: RunDetail['status'], fields: Partial<RunDetail> = {}): RunDetail {
  return run({ status, ended_at: '2026-12-01T21:13:18Z', duration_seconds: 10, cleanup_status: 'verified', ...fields })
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

/** The run's page, with the API answering this run and no events. */
async function page(detail: RunDetail): Promise<VueWrapper> {
  api.reply('GET', `/api/runs/${detail.run_id}`, { status: 200, json: detail })
  api.reply('GET', `/api/runs/${detail.run_id}/events`, { status: 200, json: [] })
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/runs', name: 'runs', component: { template: '<p>Runs</p>' } },
      { path: '/runs/compare', name: 'run-compare', component: { template: '<p>Compare</p>' } },
      { path: '/runs/:runId', name: 'run-detail', component: RunDetailView, props: true },
      { path: '/scenarios/:scenarioId', name: 'scenario-detail', component: { template: '<p>Scenario</p>' } },
    ],
  })
  await router.push({ name: 'run-detail', params: { runId: detail.run_id } })
  const wrapper = mount({ template: '<RouterView />' }, {
    global: { plugins: [pinia, router, [PrimeVue, { theme: 'none' }]], stubs: { teleport: true } },
    attachTo: document.body,
  })
  await settle()
  await flushPromises()
  return wrapper
}

describe('RunDetailView', () => {
  it('says to refresh while the run is pending', async () => {
    const wrapper = await page(run({ status: 'pending', started_at: null, duration_seconds: null }))

    expect(wrapper.find('.not-ended').text()).toBe(REFRESH_HINT)
  })

  it('says to refresh while the run is running', async () => {
    const wrapper = await page(run())

    expect(wrapper.find('.not-ended').text()).toBe(REFRESH_HINT)
  })

  it.each([
    ['passed', ended('passed')],
    ['failed', ended('failed')],
    ['error', ended('error', { error_reason: 'The range could not be started.' })],
    [
      'killed',
      ended('killed', { killed_by: 'operator', killed_at: '2026-12-01T21:13:12Z', kill_reason: 'Wrong target' }),
    ],
  ])("doesn't say it once the run has ended as %s", async (_status, detail) => {
    const wrapper = await page(detail)

    expect(wrapper.find('.not-ended').exists()).toBe(false)
    expect(wrapper.text()).not.toContain(REFRESH_HINT)
  })

  it('leaves it to the kill record while a kill is in progress', async () => {
    const wrapper = await page(
      run({ killed_by: 'operator', killed_at: '2026-12-01T21:13:12Z', kill_reason: 'Wrong target' }),
    )

    expect(wrapper.find('.not-ended').exists()).toBe(false)
    expect(wrapper.text()).toContain('This run is being stopped. Click Refresh to see the result.')
  })
})

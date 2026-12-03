// Unit tests for the comparison of runs (5.8.1): runs of one scenario side by side, by test case and
// step. The page is mounted with the real store and router at /runs/compare?runs=..., and the API is a
// fake fetch (src/__tests__/fakeApi.ts).
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { enableAutoUnmount, flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import PrimeVue from 'primevue/config'
import { createMemoryHistory, createRouter } from 'vue-router'

import { fakeApi, settle, type FakeApi } from '@/__tests__/fakeApi'
import type { RunDetail, StepResult, TestCaseResult } from '@/api/types'
import RunCompareView from '@/views/RunCompareView.vue'

const PROFILE_COMMAND = 'cat /etc/ocmer/config/target.conf'

function step(number: number, command: string, fields: Partial<StepResult>): StepResult {
  return {
    number,
    command,
    run_in: 'target',
    result: 'pass',
    container: 'ocmer-run-x-linux-target-1',
    exit_code: 0,
    duration_seconds: 0.3,
    summary: 'Passed: ended with exit code 0, as expected (0.3 s).',
    output: null,
    errors: null,
    ...fields,
  }
}

function testCase(id: string, result: TestCaseResult['result'], steps: StepResult[] | null): TestCaseResult {
  return {
    test_case_id: id,
    action: `Check ${id}.`,
    expected_outcome: `${id} is as expected.`,
    actual_outcome: steps === null ? `Observed for ${id}.` : `Step 1 of ${steps.length} ...`,
    result,
    duration_seconds: 0.6,
    steps,
  }
}

/** A finished run of the audit scenario with these settings and test cases. */
function auditRun(runId: string, profile: string, testCases: TestCaseResult[], fields: Partial<RunDetail> = {}): RunDetail {
  return {
    run_id: runId,
    scenario_id: 'scn-audit',
    scenario_name: 'Target audit',
    target_template: 'linux-basic',
    status: testCases.every((entry) => entry.result === 'pass') ? 'passed' : 'failed',
    started_at: '2026-12-01T21:13:08Z',
    ended_at: '2026-12-01T21:13:18Z',
    duration_seconds: 10,
    environment_config: { profile, replicas: '1', audit_logging: 'enabled' },
    peak_cpu_percent: 3.5,
    peak_memory_mb: 1,
    cleanup_status: 'verified',
    cleanup_error: null,
    killed_by: null,
    killed_at: null,
    kill_reason: null,
    error_reason: null,
    test_cases: testCases,
    ...fields,
  }
}

const BASELINE = auditRun('run-base', 'baseline', [
  testCase('tc-os', 'pass', [step(1, '. /etc/os-release && echo "$ID $VERSION_ID"', { output: 'ubuntu 24.04' })]),
  testCase('tc-profile', 'fail', [
    step(1, PROFILE_COMMAND, {
      result: 'fail',
      summary: 'Failed: ended with exit code 0, but its output doesn\'t contain "profile=lab" (0.3 s).',
      output: 'profile=baseline',
    }),
    step(2, 'grep -q lab /etc/ocmer/config/target.conf', {
      result: 'not_run',
      container: null,
      exit_code: null,
      duration_seconds: null,
      summary: null,
    }),
  ]),
  testCase('tc-data', 'pass', null),
])

const LAB = auditRun('run-lab', 'lab', [
  testCase('tc-os', 'pass', [step(1, '. /etc/os-release && echo "$ID $VERSION_ID"', { output: 'ubuntu 24.04' })]),
  testCase('tc-profile', 'pass', [
    step(1, PROFILE_COMMAND, {
      summary: 'Passed: ended with exit code 0, as expected, and its output contains "profile=lab" (0.3 s).',
      output: 'profile=lab',
    }),
    step(2, 'grep -q lab /etc/ocmer/config/target.conf', {}),
  ]),
  testCase('tc-data', 'pass', null),
])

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

/** The comparison page for these runs, each answered as given (a run, or a status and detail). */
async function page(runs: (RunDetail | { runId: string; status: number; detail: string })[]): Promise<VueWrapper> {
  for (const run of runs) {
    if ('run_id' in run) api.reply('GET', `/api/runs/${run.run_id}`, { status: 200, json: run })
    else api.reply('GET', `/api/runs/${run.runId}`, { status: run.status, json: { detail: run.detail } })
  }
  const ids = runs.map((run) => ('run_id' in run ? run.run_id : run.runId))
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/runs', name: 'runs', component: { template: '<p>Runs</p>' } },
      { path: '/runs/compare', name: 'run-compare', component: RunCompareView },
      { path: '/runs/:runId', name: 'run-detail', component: { template: '<p>Run</p>' } },
      { path: '/scenarios/:scenarioId', name: 'scenario-detail', component: { template: '<p>Scenario</p>' } },
    ],
  })
  await router.push({ name: 'run-compare', query: { runs: ids.join(',') } })
  const wrapper = mount({ template: '<RouterView />' }, {
    global: { plugins: [pinia, router, [PrimeVue, { theme: 'none' }]], stubs: { teleport: true } },
    attachTo: document.body,
  })
  await settle()
  await flushPromises()
  return wrapper
}

/** The table's row for a test case. */
const row = (wrapper: VueWrapper, testCaseId: string) =>
  wrapper.findAll('.comparison tbody tr').find((found) => found.find('.case-id').exists() && found.find('.case-id').text() === testCaseId)!

const listedTestCases = (wrapper: VueWrapper) => wrapper.findAll('.comparison .case-id').map((found) => found.text())

describe('RunCompareView', () => {
  it('heads a column for each run with its settings, and marks the setting that differs', async () => {
    const wrapper = await page([BASELINE, LAB])

    const heads = wrapper.findAll('.column-head').map((found) => found.text())
    expect(heads).toEqual(['Run 1 linux-basic, baseline profile, 1 target', 'Run 2 linux-basic, lab profile, 1 target'])
    const cards = wrapper.findAll('.run-card')
    expect(cards.map((card) => card.find('.run-link').attributes('href'))).toEqual(['/runs/run-base', '/runs/run-lab'])
    const differing = cards[0]!.findAll('.settings .differs dt').map((found) => found.text())
    expect(differing).toEqual(['Profile'])
    expect(wrapper.text()).toContain('Target audit')
  })

  it('shows and marks the target template when the runs are of different target types', async () => {
    // The same scenario run as linux-ssh (1.8): the target type is what changed, so it must show.
    const ssh = { ...BASELINE, run_id: 'run-ssh', target_template: 'linux-ssh' }

    const wrapper = await page([BASELINE, ssh])

    expect(wrapper.findAll('.column-head').map((found) => found.text())).toEqual([
      'Run 1 linux-basic, baseline profile, 1 target',
      'Run 2 linux-ssh, baseline profile, 1 target',
    ])
    const card = wrapper.findAll('.run-card')[1]!
    expect(card.findAll('.settings .differs dt').map((found) => found.text())).toEqual(['Target template'])
    expect(card.findAll('.settings .differs dd').map((found) => found.text())).toEqual(['linux-ssh'])
  })

  it("shows the profile and number of targets a run's record leaves out as the run had them, as its heading does", async () => {
    const unrecorded = { ...BASELINE, run_id: 'run-old', environment_config: { audit_logging: 'enabled' } }

    const wrapper = await page([unrecorded, LAB])

    const values = wrapper.findAll('.run-card')[0]!.findAll('.settings dd').map((found) => found.text())
    expect(values).toEqual(['linux-basic', 'baseline', '1', 'none'])
    expect(wrapper.findAll('.column-head')[0]!.text()).toBe('Run 1 linux-basic, baseline profile, 1 target')
  })

  it('highlights the test case whose results differ, and counts it', async () => {
    const wrapper = await page([BASELINE, LAB])

    expect(row(wrapper, 'tc-profile').classes()).toContain('differs')
    expect(row(wrapper, 'tc-os').classes()).not.toContain('differs')
    expect(row(wrapper, 'tc-profile').text()).toContain('Fail')
    expect(row(wrapper, 'tc-profile').text()).toContain('Pass')
    expect(wrapper.find('.summary').text()).toBe('3 test cases, 1 with different results')
  })

  it('lists only the test cases with different results when asked', async () => {
    const wrapper = await page([BASELINE, LAB])

    await wrapper.find('#only-differing').setValue(true)

    expect(listedTestCases(wrapper)).toEqual(['tc-profile'])
  })

  it('opens a test case to show each step, and how it ended in each run', async () => {
    const wrapper = await page([BASELINE, LAB])

    await row(wrapper, 'tc-profile').find('button').trigger('click')

    const steps = wrapper.findAll('.step')
    expect(steps.map((found) => found.find('h3').text())).toEqual(['Step 1 · In the target', 'Step 2 · In the target'])
    expect(steps[0]!.find('.command').text()).toBe(PROFILE_COMMAND)
    expect(steps[0]!.classes()).toContain('differs')
    const [inBaseline, inLab] = steps[0]!.findAll('.step-result')
    expect(inBaseline!.text()).toContain('Fail')
    expect(inBaseline!.text()).toContain('exit 0')
    expect(inBaseline!.find('.output').text()).toBe('profile=baseline')
    expect(inLab!.text()).toContain('Pass')
    expect(inLab!.find('.output').text()).toBe('profile=lab')
    const [skipped, ran] = steps[1]!.findAll('.step-result')
    expect(skipped!.text()).toContain('Not run')
    expect(skipped!.text()).not.toContain('exit')
    expect(ran!.text()).toContain('Pass')
  })

  it('shows what each run observed for a test case without step results', async () => {
    const wrapper = await page([BASELINE, LAB])

    await row(wrapper, 'tc-data').find('button').trigger('click')

    expect(wrapper.text()).toContain('No step results to compare. What each run observed:')
    expect(wrapper.findAll('.steps .output').map((found) => found.text())).toEqual([
      'Observed for tc-data.',
      'Observed for tc-data.',
    ])
  })

  it("names a run that can't be loaded, and still compares the others", async () => {
    const wrapper = await page([BASELINE, { runId: 'run-gone', status: 404, detail: 'Run run-gone not found' }, LAB])

    expect(wrapper.text()).toContain('There is no run run-gone.')
    expect(wrapper.findAll('.column-head')).toHaveLength(2)
  })

  it('refuses to line up runs of different scenarios', async () => {
    const other = { ...LAB, run_id: 'run-other', scenario_id: 'scn-other' }

    const wrapper = await page([BASELINE, other])

    expect(wrapper.text()).toContain('These runs are of different scenarios (scn-audit, scn-other)')
    expect(wrapper.find('.comparison').exists()).toBe(false)
  })

  it('says how to choose runs when fewer than two are named', async () => {
    const wrapper = await page([BASELINE])

    expect(wrapper.text()).toContain('Choose two or more runs of one scenario to compare.')
    expect(api.calls).toEqual([])
  })

  it("says how many of the runs haven't ended yet", async () => {
    const running = { ...LAB, status: 'running' as const, ended_at: null }

    const wrapper = await page([BASELINE, running])

    expect(wrapper.text()).toContain("1 of these runs hasn't ended yet. Refresh to see results as they come in.")
  })
})

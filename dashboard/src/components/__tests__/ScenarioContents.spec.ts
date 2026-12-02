// Unit tests for ScenarioContents (5.5.6, 5.5.3) with 2.6.1's steps: each test case shows the exact
// commands a run carries out and when each passes, which is what a reviewer approves.
import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import PrimeVue from 'primevue/config'

import type { SavedScenarioDetail } from '@/api/types'
import ScenarioContents from '@/components/ScenarioContents.vue'
import scnD from '@/mocks/fixtures/scenarios/scn-d.json'

const WAITING = scnD as SavedScenarioDetail

function contents(detail: SavedScenarioDetail) {
  const wrapper = mount(ScenarioContents, {
    props: { detail, showDecision: false },
    global: { plugins: [[PrimeVue, { theme: 'none' }]] },
  })
  const header = wrapper.findAll('thead th').map((cell) => cell.text())
  const rows = wrapper.findAll('tbody tr').map((row) => row.findAll('td'))
  return { wrapper, header, rows }
}

describe('ScenarioContents', () => {
  it("shows each test case's steps in order: the command, when it passes and its time limit", () => {
    const { header, rows } = contents(WAITING)

    expect(header).toEqual(['ID', 'Action', 'Expected outcome', 'Steps'])
    const steps = rows[0]![3]!.findAll('li')
    expect(steps).toHaveLength(2)
    expect(steps[0]!.find('code').text()).toBe('cat /etc/ocmer/config/target.conf')
    expect(steps[0]!.find('.check').text()).toBe(
      'Passes when it exits with 0 and its output contains "profile=baseline". Time limit 30 s (the default).',
    )
    expect(steps[1]!.find('code').text()).toBe('test -e /root/.ssh/id_rsa')
    expect(steps[1]!.find('.check').text()).toBe('Passes when it exits with 1. Time limit 10 s.')
  })

  it("says a test case without steps isn't run", () => {
    const { rows } = contents(WAITING)

    expect(rows[1]![3]!.find('li').exists()).toBe(false)
    expect(rows[1]![3]!.text()).toBe('None, so a run records it as not run.')
  })

  it('shows a command whole, with its own line breaks', () => {
    const detail = structuredClone(WAITING)
    detail.scenario.test_cases[0]!.steps = [
      { action_type: 'CLI_COMMAND', command: 'cd /target-data &&\n  ls -la', expected_exit_code: 0 },
    ]

    const { rows } = contents(detail)

    expect(rows[0]![3]!.find('code').element.textContent).toBe('cd /target-data &&\n  ls -la')
  })
})

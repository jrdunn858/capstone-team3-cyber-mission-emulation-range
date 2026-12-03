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

  it("says a test case without steps isn't run, and that the run then ends as Failed", () => {
    const { rows } = contents(WAITING)

    expect(rows[1]![3]!.find('li').exists()).toBe(false)
    expect(rows[1]![3]!.text()).toBe('None, so a run records it as not run and ends as Failed.')
  })

  it("doesn't mention a tool container when the scenario has none", () => {
    const { wrapper } = contents(WAITING)

    expect(wrapper.text()).not.toContain('Tool container')
    expect(wrapper.text()).not.toContain('Runs in')
  })

  it('names the tool image for the reviewer, and where each step runs (2.6.2)', () => {
    const detail = structuredClone(WAITING)
    detail.scenario.environment_config = { ...detail.scenario.environment_config, tool_image: 'nicolaka/netshoot:v0.13' }
    detail.scenario.test_cases[0]!.steps = [
      { action_type: 'CLI_COMMAND', command: 'ping -c 1 -W 2 linux-target', expected_exit_code: 0, run_in: 'tool' },
      { action_type: 'CLI_COMMAND', command: 'test -d /target-data', expected_exit_code: 0 },
    ]

    const { wrapper, rows } = contents(detail)

    const field = wrapper.findAll('.scenario-fields > div').find((entry) => entry.find('dt').text() === 'Tool container')
    expect(field?.find('dd code').text()).toBe('nicolaka/netshoot:v0.13')
    expect(field?.find('dd').text()).toContain("Docker downloads the image if this computer doesn't have it.")
    const checks = rows[0]![3]!.findAll('.check').map((check) => check.text())
    expect(checks).toEqual([
      'Runs in the tool container. Passes when it exits with 0. Time limit 30 s (the default).',
      'Runs in a target, as root. Passes when it exits with 0. Time limit 30 s (the default).',
    ])
  })

  it('shows a command whole, with its own line breaks', () => {
    const detail = structuredClone(WAITING)
    detail.scenario.test_cases[0]!.steps = [
      { action_type: 'CLI_COMMAND', command: 'cd /target-data &&\n  ls -la', expected_exit_code: 0 },
    ]

    const { rows } = contents(detail)

    expect(rows[0]![3]!.find('code').element.textContent).toBe('cd /target-data &&\n  ls -la')
  })

  describe('a draft Draft with AI made (3.7)', () => {
    const ORIGIN = { goal: 'Check the lab profile', model: 'llama3.2:3b' }

    it('says the AI wrote it, for which goal, and shows what to look at under the right step', () => {
      const detail: SavedScenarioDetail = {
        ...structuredClone(WAITING),
        ai: {
          ...ORIGIN,
          mode: 'write',
          template_id: null,
          flags: [
            {
              test_case_id: WAITING.scenario.test_cases[0]!.test_case_id,
              step: 2,
              kind: 'changes_target',
              message: 'Changes the target (rm).',
            },
          ],
        },
      }

      const { wrapper, rows } = contents(detail)

      const field = wrapper.findAll('.scenario-fields > div').find((div) => div.find('dt').text() === 'Drafted with AI')
      expect(field!.find('dd').text()).toBe('Written by the AI (llama3.2:3b) for the goal “Check the lab profile”.')
      const steps = rows[0]![3]!.findAll('li')
      expect(steps[0]!.find('.flag').exists()).toBe(false)
      expect(steps[1]!.find('.flag').text()).toBe('Changes the target (rm).')
    })

    it('says which template a copied draft came from, and a scenario a person wrote says nothing', () => {
      const copied = contents({
        ...structuredClone(WAITING),
        ai: { ...ORIGIN, mode: 'template', template_id: 'linux-basic-os-check', flags: [] },
      })
      const written = contents({ ...structuredClone(WAITING), ai: null })

      expect(copied.wrapper.text()).toContain(
        'Copied by the AI planner (llama3.2:3b) from its template linux-basic-os-check for the goal “Check the lab profile”.',
      )
      expect(written.wrapper.text()).not.toContain('Drafted with AI')
    })
  })
})

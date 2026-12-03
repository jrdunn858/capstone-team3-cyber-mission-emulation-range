// Unit tests for how the scenario and review pages word a test case's steps (2.6.1), and where each
// runs (2.6.2).
import { describe, expect, it } from 'vitest'

import type { ScenarioTestStep } from '@/api/types'
import {
  STEP_TIME_LIMIT_DEFAULT,
  passCheckText,
  placeText,
  timeLimitText,
  withoutSteps,
  withoutStepsWarning,
} from '@/utils/scenarioSteps'
import formatFile from '../../../../data/scenario.schema.json'

const step = (overrides: Partial<ScenarioTestStep> = {}): ScenarioTestStep => ({
  action_type: 'CLI_COMMAND',
  command: 'cat /etc/ocmer/config/target.conf',
  expected_exit_code: 0,
  ...overrides,
})

describe('withoutSteps', () => {
  const WITH = { steps: [step()] }

  it('counts the test cases with no steps, whether left out or an empty list', () => {
    expect(withoutSteps([WITH, {}, { steps: [] }, WITH])).toBe(2)
    expect(withoutSteps([WITH, WITH])).toBe(0)
    expect(withoutSteps([])).toBe(0)
  })

  it('warns that a run ends as Failed, saying how many test cases have none', () => {
    expect(withoutStepsWarning([WITH, WITH])).toBeUndefined()
    expect(withoutStepsWarning([{}])).toBe(
      'The test case has no steps (the commands a run carries out), so a run checks nothing and ends as Failed.',
    )
    expect(withoutStepsWarning([{}, { steps: [] }])).toBe(
      'None of the 2 test cases has steps (the commands a run carries out), so a run checks nothing and ends as Failed.',
    )
    expect(withoutStepsWarning([WITH, {}, WITH])).toBe(
      '1 of 3 test cases has no steps (the commands a run carries out). A run records it as not run, and ends as Failed.',
    )
    expect(withoutStepsWarning([WITH, {}, {}])).toBe(
      '2 of 3 test cases have no steps (the commands a run carries out). A run records them as not run, and ends as Failed.',
    )
  })
})

describe('passCheckText', () => {
  it('says the exit code, and the output text when the step has one', () => {
    expect(passCheckText(step())).toBe('Passes when it exits with 0.')
    expect(passCheckText(step({ expected_output: 'profile=lab' }))).toBe(
      'Passes when it exits with 0 and its output contains "profile=lab".',
    )
    expect(passCheckText(step({ command: 'test -e /root/.ssh/id_rsa', expected_exit_code: 1 }))).toBe(
      'Passes when it exits with 1.',
    )
  })
})

describe('timeLimitText', () => {
  it("says the step's own time limit, or the default", () => {
    expect(timeLimitText(step({ timeout_seconds: 10 }))).toBe('Time limit 10 s')
    expect(timeLimitText(step())).toBe('Time limit 30 s (the default)')
  })

  it('uses the default the format says', () => {
    const timeout = formatFile.$defs.test_step.properties.timeout_seconds
    expect(timeout.description).toContain(`${STEP_TIME_LIMIT_DEFAULT} when it's left out`)
  })
})

describe('placeText (2.6.2)', () => {
  it('says where each step runs when the scenario has a tool container', () => {
    expect(placeText(step({ run_in: 'tool' }), true)).toBe('Runs in the tool container.')
    expect(placeText(step({ run_in: 'target' }), true)).toBe('Runs in a target, as root.')
    expect(placeText(step(), true)).toBe('Runs in a target, as root.')
  })

  it("says nothing when there's no tool container, since every step runs in a target", () => {
    expect(placeText(step(), false)).toBeUndefined()
    expect(placeText(step({ run_in: 'target' }), false)).toBeUndefined()
  })
})

// Unit tests for how the scenario and review pages word a test case's steps (2.6.1).
import { describe, expect, it } from 'vitest'

import type { ScenarioTestStep } from '@/api/types'
import { STEP_TIME_LIMIT_DEFAULT, passCheckText, timeLimitText } from '@/utils/scenarioSteps'
import formatFile from '../../../../data/scenario.schema.json'

const step = (overrides: Partial<ScenarioTestStep> = {}): ScenarioTestStep => ({
  action_type: 'CLI_COMMAND',
  command: 'cat /etc/ocmer/config/target.conf',
  expected_exit_code: 0,
  ...overrides,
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

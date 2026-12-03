// How a scenario's page and its review page word a test case's steps (2.6.1): the exact commands a
// reviewer approves, where each one runs (2.6.2), and how each one is judged. The rules are the
// backend's (TestStep.passes, TestStep.time_limit_seconds and TestStep.runs_in_tool in
// ocmer/api/schemas/scenarios.py).

import type { ScenarioTestCase, ScenarioTestStep } from '@/api/types'

/**
 * How many of a scenario's test cases have no steps. A run has nothing to carry out for such a test
 * case, so it records it as not run, and a run with a test case that didn't run ends as Failed
 * (RunStatus.FAILED in ocmer/api/schemas/runs.py). Pages say so before the scenario is run.
 */
export function withoutSteps(testCases: readonly Pick<ScenarioTestCase, 'steps'>[]): number {
  return testCases.filter((testCase) => !testCase.steps?.length).length
}

/**
 * What a scenario's page says above its test cases when a run of it can't pass, or undefined when every
 * test case has steps: "None of the 2 test cases has steps…", or "1 of 4 test cases has no steps…".
 */
export function withoutStepsWarning(testCases: readonly Pick<ScenarioTestCase, 'steps'>[]): string | undefined {
  const missing = withoutSteps(testCases)
  if (missing === 0) return undefined
  const steps = 'steps (the commands a run carries out)'
  if (missing === testCases.length) {
    const none = missing === 1 ? 'The test case has no' : `None of the ${missing} test cases has`
    return `${none} ${steps}, so a run checks nothing and ends as Failed.`
  }
  const some = missing === 1 ? 'has' : 'have'
  const them = missing === 1 ? 'it' : 'them'
  return `${missing} of ${testCases.length} test cases ${some} no ${steps}. A run records ${them} as not run, and ends as Failed.`
}

/**
 * Where the step runs, for a scenario with a tool container: "Runs in the tool container." or "Runs in
 * a target, as root.". Without a tool container every step runs in a target, so there's nothing to
 * say (undefined).
 */
export function placeText(step: ScenarioTestStep, hasTool: boolean): string | undefined {
  if (step.run_in === 'tool') return 'Runs in the tool container.'
  return hasTool ? 'Runs in a target, as root.' : undefined
}

/** How long a step may run when it doesn't say, in seconds. */
export const STEP_TIME_LIMIT_DEFAULT = 30

/** When the step passes, e.g. 'Passes when it exits with 0 and its output contains "profile=lab".' */
export function passCheckText(step: ScenarioTestStep): string {
  const exit = `Passes when it exits with ${step.expected_exit_code}`
  return step.expected_output === undefined ? `${exit}.` : `${exit} and its output contains "${step.expected_output}".`
}

/** How long the step may run, e.g. "Time limit 10 s", or "Time limit 30 s (the default)" when it doesn't say. */
export function timeLimitText(step: ScenarioTestStep): string {
  return step.timeout_seconds === undefined
    ? `Time limit ${STEP_TIME_LIMIT_DEFAULT} s (the default)`
    : `Time limit ${step.timeout_seconds} s`
}

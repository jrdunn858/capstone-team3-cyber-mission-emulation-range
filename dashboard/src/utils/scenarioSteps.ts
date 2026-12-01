// How a scenario's page and its review page word a test case's steps (2.6.1): the exact commands a
// reviewer approves, where each one runs (2.6.2), and how each one is judged. The rules are the
// backend's (TestStep.passes, TestStep.time_limit_seconds and TestStep.runs_in_tool in
// ocmer/api/schemas/scenarios.py).

import type { ScenarioTestStep } from '@/api/types'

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

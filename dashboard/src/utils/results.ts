// How test case and step results are shown: a word and a color for each, the same on the run detail
// page's results table (5.3.5) and the comparison of runs (5.8.1).

import type { TagProps } from 'primevue/tag'

import type { StepOutcome, TestCaseOutcome } from '@/api/types'

export interface ResultLabel {
  label: string
  severity: TagProps['severity']
}

// One label per result, colored like the run status badges (StatusBadge.vue). Typing this as a
// Record means the type check fails if a result is added to TestCaseOutcome without a label here.
const RESULTS: Record<TestCaseOutcome, ResultLabel> = {
  pass: { label: 'Pass', severity: 'success' }, // green
  fail: { label: 'Fail', severity: 'danger' }, // red: the observed outcome didn't match
  error: { label: 'Error', severity: 'warn' }, // orange: couldn't be evaluated
  not_run: { label: 'Not run', severity: 'secondary' }, // gray: the run ended before it ran
  pending: { label: 'Pending', severity: 'secondary' }, // gray: waiting to run
}

/** The label for a test case's or a step's result. One this dashboard doesn't know is shown as-is in gray. */
export function resultLabel(result: TestCaseOutcome | StepOutcome): ResultLabel {
  return RESULTS[result] ?? { label: result, severity: 'secondary' }
}

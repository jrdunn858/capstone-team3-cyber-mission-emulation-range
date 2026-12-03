// Unit tests for TestCaseResultsTable (5.3.5), task 5.6.1: the rows, each result's label and the
// summary line, including a run with no test cases.
import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import PrimeVue from 'primevue/config'
import Tag from 'primevue/tag'

import type { RunDetail, TestCaseOutcome, TestCaseResult } from '@/api/types'
import TestCaseResultsTable from '@/components/TestCaseResultsTable.vue'
import run0002 from '@/mocks/fixtures/runs/run-0002.json'
import run0004 from '@/mocks/fixtures/runs/run-0004.json'

const FAILED = run0002 as RunDetail
const KILLED = run0004 as RunDetail

function table(testCases: TestCaseResult[]) {
  const wrapper = mount(TestCaseResultsTable, {
    props: { testCases },
    global: { plugins: [[PrimeVue, { theme: 'none' }]] },
  })
  const rows = wrapper.findAll('tbody tr').map((row) => row.findAll('td').map((cell) => cell.text()))
  return { wrapper, rows, summary: wrapper.find('.summary').text() }
}

function testCase(id: string, result: TestCaseOutcome): TestCaseResult {
  return {
    test_case_id: id,
    action: `Action ${id}`,
    expected_outcome: `Expected ${id}`,
    actual_outcome: null,
    result,
    duration_seconds: null,
  }
}

describe('TestCaseResultsTable', () => {
  it('shows each test case in scenario order, with what it did, what was expected and seen, and how long it took', () => {
    const { rows } = table(FAILED.test_cases)

    expect(rows).toHaveLength(5)
    expect(rows.map((row) => row[0])).toEqual(['tc-01', 'tc-02', 'tc-03', 'tc-04', 'tc-05'])
    expect(rows[1]).toEqual([
      'tc-02',
      'Placeholder action 2',
      'Placeholder expected outcome 2',
      'Placeholder observed outcome 2 (differs from expected)',
      'Fail',
      '13s',
    ])
  })

  it('counts the results above the table', () => {
    expect(table(FAILED.test_cases).summary).toBe('5 test cases: 3 passed, 2 failed')
    expect(table(KILLED.test_cases).summary).toBe('3 test cases: 1 passed, 2 not run')
  })

  it('shows "—" for the outcome and duration of a test case that has not run', () => {
    const { rows } = table(KILLED.test_cases)

    expect(rows[1]?.slice(3)).toEqual(['—', 'Not run', '—'])
  })

  it("keeps the line breaks of what a run's steps observed (2.6.3)", () => {
    const observed =
      'Step 1 of 1, in target ocmer-run-1-linux-target-1: cat /etc/ocmer/config/target.conf\n' +
      'Passed: ended with exit code 0, as expected, and its output contains "profile=lab" (0.2 s).\n' +
      'Output: profile=lab'
    const { wrapper } = table([{ ...testCase('tc-01', 'pass'), actual_outcome: observed }])

    const outcome = wrapper.find('tbody td .outcome')
    expect(outcome.element.textContent).toBe(observed)
    // pre-wrap shows each line break; scoped styles aren't applied here, so the class is what's checked.
    expect(outcome.classes()).toContain('outcome')
  })

  it.each<[TestCaseOutcome, string, string]>([
    ['pass', 'Pass', 'success'],
    ['fail', 'Fail', 'danger'],
    ['error', 'Error', 'warn'],
    ['not_run', 'Not run', 'secondary'],
    ['pending', 'Pending', 'secondary'],
  ])('labels a %s result "%s" in the %s color', (result, label, severity) => {
    const { wrapper } = table([testCase('tc-01', result)])
    const tag = wrapper.findComponent(Tag)

    expect(tag.text()).toBe(label)
    expect(tag.props('severity')).toBe(severity)
  })

  it('counts every kind of result, in a fixed order, and says "test case" for one', () => {
    const results: TestCaseOutcome[] = ['pending', 'not_run', 'error', 'fail', 'pass']
    expect(table(results.map((result, index) => testCase(`tc-0${index + 1}`, result))).summary).toBe(
      '5 test cases: 1 passed, 1 failed, 1 errored, 1 not run, 1 pending',
    )
    expect(table([testCase('tc-01', 'pass')]).summary).toBe('1 test case: 1 passed')
  })

  it("shows a result this dashboard doesn't know as it is, in gray", () => {
    const { wrapper } = table([testCase('tc-01', 'skipped' as TestCaseOutcome)])
    const tag = wrapper.findComponent(Tag)

    expect(tag.text()).toBe('skipped')
    expect(tag.props('severity')).toBe('secondary')
  })

  it('says so for a run with no test cases', () => {
    const { wrapper, summary } = table([])

    expect(summary).toBe('0 test cases')
    expect(wrapper.find('tbody').text()).toBe('This run has no test cases.')
  })

  it("is headed Test case results, or a title of its own, as a draft's trial results are (3.7)", () => {
    const { wrapper } = table([testCase('tc-01', 'pass')])
    const trial = mount(TestCaseResultsTable, {
      props: { testCases: [testCase('tc-01', 'pass')], title: 'Trial results' },
      global: { plugins: [[PrimeVue, { theme: 'none' }]] },
    })

    expect(wrapper.find('h2').text()).toBe('Test case results')
    expect(trial.find('h2').text()).toBe('Trial results')
  })
})

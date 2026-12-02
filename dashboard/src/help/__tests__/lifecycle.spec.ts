// Unit tests for the Help page's content (task 5.10.1): how a part's status follows from its rows, the
// For now list's wording, and the terms, which use the dashboard's own words.
import { describe, expect, it } from 'vitest'

import {
  FOR_NOW,
  REPEAT,
  STEPS,
  STOP,
  statusOf,
  workSource,
  type LifecyclePart,
  type WorkItem,
} from '@/help/lifecycle'
import { TERM_GROUPS } from '@/help/terms'

const row = (fields: Partial<WorkItem> = {}): WorkItem => ({ title: 'Something', jira: [], ...fields })

describe('workSource', () => {
  it("says in a user's words whether a For now line is going away", () => {
    expect(workSource(row({ jira: ['SCRUM-52'], task: '5.7.1', epic: 5 }))).toBe('planned')
    expect(workSource(row({ jira: ['SCRUM-52'], task: '5.7.1', epic: 5, pr: 90 }))).toBe('in review')
    expect(workSource(row())).toBe('not planned yet')
  })
})

describe('the diagram', () => {
  it("shows each part's status from its rows", () => {
    const parts: [string, LifecyclePart][] = [
      ...STEPS.map((step): [string, LifecyclePart] => [step.title, step]),
      ['Run it again', REPEAT],
      ['Stop a run', STOP],
    ]
    const statuses = Object.fromEntries(parts.map(([name, part]) => [name, statusOf(part)]))

    expect(statuses).toEqual({
      'Write a scenario': 'partly-available',
      'Approve the scenario': 'available',
      'Start a run': 'partly-available',
      'Watch the run': 'partly-available',
      'Review the results': 'available',
      // Comparing runs (5.8) is in the dashboard, so nothing limits it any more.
      'Run it again': 'available',
      'Stop a run': 'available',
    })
  })

  it('lists no work a merged pull request finished', () => {
    // PR 67 (5.14.2 and 5.14.3) merged on Nov 16, 2026.
    const tasks = [...STEPS, REPEAT, STOP].flatMap((part) => part.details.remaining.map((item) => item.task))
    expect(tasks).not.toContain('5.14.2')
    expect(tasks).not.toContain('5.14.3')
    expect(FOR_NOW.flatMap((group) => group.items).some((item) => item.pr === 67)).toBe(false)
  })
})

describe('the terms', () => {
  const terms = TERM_GROUPS.flatMap((group) => group.terms)

  it('each have a definition and an example, and appear once', () => {
    for (const term of terms) {
      expect(term.definition, term.term).not.toBe('')
      expect(term.example, term.term).not.toBe('')
    }
    expect(new Set(terms.map((term) => term.term)).size).toBe(terms.length)
  })

  it('explain the words a user meets on the New scenario page and the run page', () => {
    const names = terms.map((term) => term.term)
    for (const word of ['Step', 'Environment settings', 'Tool container', 'Event log', 'Target']) {
      expect(names, word).toContain(word)
    }
    // The dashboard calls OCMER's AI Draft with AI and the AI planner, so the terms do too.
    expect(names.some((name) => name.startsWith('Draft with AI'))).toBe(true)
  })

  it('say Run with… can give a run another target template, and compare a scenario on each (5.8.3, 1.8.1)', () => {
    const start = STEPS.find((step) => step.title === 'Start a run')!
    expect(start.details.dashboard).toContain('Run with… runs it on another target template')
    const template = terms.find((term) => term.term === 'Target template')!
    expect(template.definition).toContain('the one Run with… gives the run')
    const comparison = terms.find((term) => term.term === 'Comparison of runs')!
    expect(comparison.definition).toContain('on linux-basic and on linux-ssh')
  })
})

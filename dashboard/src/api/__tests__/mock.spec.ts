// Unit tests for mock mode's answers about the New scenario form (5.5.2): the format with its template
// list, the examples to start from, the page names a scenario can't have as its ID, and Draft with AI.
// Each answers as the backend does (backend/tests/test_scenario_format_api.py,
// test_example_scenarios_api.py and test_scenario_drafts_api.py).
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { ApiError } from '@/api/client'
import { mockRequest } from '@/api/mock'
import type { ExampleScenario, SavedDraft, SavedScenarioDetail, ScenarioSchema, ScenarioSummary } from '@/api/types'
import formatFile from '../../../../data/scenario.schema.json'
import aiCatalog from '../../../../data/ai/approved-templates.json'
import minimalBaseline from '../../../../data/examples/valid/minimal-baseline.json'

describe('GET /api/scenarios/schema', () => {
  it('is the format file with its templates listed, and none chosen since there are two', async () => {
    const served = (await mockRequest('GET', '/api/scenarios/schema')) as ScenarioSchema

    expect(served.properties?.target_template?.enum).toEqual(['linux-basic', 'linux-ssh'])
    expect(served.properties?.target_template?.default).toBeUndefined()
    const { enum: _listed, default: _chosen, ...field } = served.properties!.target_template!
    expect({ ...served, properties: { ...served.properties, target_template: field } }).toEqual(formatFile)
  })
})

describe('GET /api/scenarios/examples', () => {
  it('lists the example files by name, then the AI catalog templates, each as written', async () => {
    const examples = (await mockRequest('GET', '/api/scenarios/examples')) as ExampleScenario[]

    expect(examples.map(({ source, example_id }) => `${source}:${example_id}`)).toEqual([
      'example_file:minimal-baseline',
      'example_file:multi-step-audit',
      'example_file:ssh-password-auth',
      'example_file:tool-network-check',
      ...aiCatalog.templates.map((template) => `ai_template:${template.template_id}`),
    ])
    expect(examples[0]?.scenario).toEqual(minimalBaseline)
    expect(examples[4]?.scenario).toEqual(aiCatalog.templates[0]?.scenario)
  })

  it("gives each AI template the goals Draft with AI offers, and an example file none", async () => {
    const examples = (await mockRequest('GET', '/api/scenarios/examples')) as ExampleScenario[]

    expect(examples.filter((example) => example.source === 'example_file').every((example) => !('supported_goals' in example))).toBe(true)
    expect(examples.filter((example) => example.source === 'ai_template').map((example) => example.supported_goals)).toEqual(
      aiCatalog.templates.map((template) => template.supported_goals),
    )
  })
})

describe('POST /api/scenarios/drafts', () => {
  beforeEach(() => {
    vi.useFakeTimers()
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  /** The mock's answer, with its delays run at once. */
  async function answer(method: string, path: string, body?: unknown): Promise<unknown> {
    const answered = mockRequest(method, path, body)
    answered.catch(() => {})
    await vi.runAllTimersAsync()
    return answered
  }

  it('saves the AI template for one of its goals waiting for approval, under the next free ID and name', async () => {
    const [template] = aiCatalog.templates
    const before = (await answer('GET', '/api/scenarios/approval-counts')) as { pending_approval: number }

    const first = (await answer('POST', '/api/scenarios/drafts', { goal: template!.supported_goals[0] })) as SavedDraft
    // The goal's capitals don't matter.
    const second = (await answer('POST', '/api/scenarios/drafts', {
      goal: template!.supported_goals[1]!.toUpperCase(),
    })) as SavedDraft

    expect(first).toEqual({
      scenario_id: template!.scenario.scenario_id,
      scenario_name: template!.scenario.scenario_name,
      approval_status: 'pending_approval',
      template_id: template!.template_id,
      model: 'llama3.2:3b',
    })
    expect([second.scenario_id, second.scenario_name]).toEqual([
      `${template!.scenario.scenario_id}-2`,
      `${template!.scenario.scenario_name} (2)`,
    ])
    const saved = (await answer('GET', `/api/scenarios/${second.scenario_id}`)) as SavedScenarioDetail
    expect(saved.approval.approval_status).toBe('pending_approval')
    expect(saved.scenario.test_cases).toEqual(template!.scenario.test_cases)
    const waiting = (await answer('GET', '/api/scenarios?approval_status=pending_approval')) as ScenarioSummary[]
    expect(waiting.map((summary) => summary.scenario_id)).toEqual(
      expect.arrayContaining([first.scenario_id, second.scenario_id]),
    )
    const after = (await answer('GET', '/api/scenarios/approval-counts')) as { pending_approval: number }
    expect(after.pending_approval).toBe(before.pending_approval + 2)
  })

  it("refuses a goal no template supports with the AI planner's 422", async () => {
    const drafting = answer('POST', '/api/scenarios/drafts', { goal: 'Hack the planet' })

    await expect(drafting).rejects.toMatchObject({
      status: 422,
      detail: 'The goal is not supported by the available scenario templates.',
    })
  })

  it.each([
    [{}, 'Field required'],
    [{ goal: '   ' }, 'Value error, Enter a goal containing more than whitespace.'],
    [{ goal: 'x'.repeat(1001) }, 'String should have at most 1000 characters'],
    [{ goal: aiCatalog.templates[0]!.supported_goals[0], model: 'other' }, 'Extra inputs are not permitted'],
  ])("refuses %j as the backend's request model does", async (body, detail) => {
    await expect(answer('POST', '/api/scenarios/drafts', body)).rejects.toMatchObject({ status: 422, detail })
  })
})

describe('POST /api/scenarios', () => {
  it('refuses examples as a scenario ID, in any mix of capitals, since it names a page', async () => {
    const saving = mockRequest('POST', '/api/scenarios', { ...minimalBaseline, scenario_id: 'Examples' })

    await expect(saving).rejects.toBeInstanceOf(ApiError)
    await expect(saving).rejects.toMatchObject({
      status: 422,
      errors: [{ path: 'scenario_id', type: 'reserved_scenario_id' }],
    })
  })
})

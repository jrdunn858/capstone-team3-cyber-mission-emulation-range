// Unit tests for mock mode's answers about the New scenario form (5.5.2): the format with its template
// list, the examples to start from, the page names a scenario can't have as its ID, and Draft with AI.
// Each answers as the backend does (backend/tests/test_scenario_format_api.py,
// test_example_scenarios_api.py and test_scenario_drafts_api.py).
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { ApiError } from '@/api/client'
import { mockRequest } from '@/api/mock'
import type {
  ExampleScenario,
  RunDetail,
  RunsToCompare,
  RunSummary,
  SavedDraft,
  SavedScenarioDetail,
  ScenarioSchema,
  ScenarioSummary,
  ScenarioTrial,
} from '@/api/types'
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
      mode: 'template',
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
    // Where it came from, as the backend saves it with the draft (3.7): the goal as typed, trimmed.
    expect(saved.ai).toEqual({
      mode: 'template',
      goal: template!.supported_goals[1]!.toUpperCase(),
      model: 'llama3.2:3b',
      template_id: template!.template_id,
      flags: [],
    })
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
    [{ goal: 'Check the hostname', mode: 'freestyle' }, "Input should be 'template' or 'write'"],
  ])("refuses %j as the backend's request model does", async (body, detail) => {
    await expect(answer('POST', '/api/scenarios/drafts', body)).rejects.toMatchObject({ status: 422, detail })
  })

  it('with mode write, saves the draft the AI "wrote" for any goal, with where it came from and its review flags', async () => {
    const drafted = (await answer('POST', '/api/scenarios/drafts', {
      goal: '  Check the lab hostname  ',
      mode: 'write',
    })) as SavedDraft

    expect(drafted).toMatchObject({
      scenario_name: expect.stringMatching(/^Lab hostname check/),
      approval_status: 'pending_approval',
      mode: 'write',
      template_id: null,
      model: 'llama3.2:3b',
    })
    const saved = (await answer('GET', `/api/scenarios/${drafted.scenario_id}`)) as SavedScenarioDetail
    expect(saved.ai).toEqual({
      mode: 'write',
      goal: 'Check the lab hostname',
      model: 'llama3.2:3b',
      template_id: null,
      flags: [expect.objectContaining({ test_case_id: 'tc-lab-hostname', step: 2, kind: 'reads_only' })],
    })
    expect(saved.scenario.test_cases[0]!.steps).toHaveLength(2)
  })

  it("with mode write, refuses a goal about SSH with the AI's reason, as the real AI should", async () => {
    const drafting = answer('POST', '/api/scenarios/drafts', { goal: 'Is SSH password login off?', mode: 'write' })

    await expect(drafting).rejects.toMatchObject({
      status: 422,
      detail: expect.stringMatching(/^The AI says this target can't check the goal: The target has no SSH server/),
    })
  })
})

describe('POST /api/scenarios/{scenario_id}/trial', () => {
  beforeEach(() => {
    vi.useFakeTimers()
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  async function answer(method: string, path: string, body?: unknown): Promise<unknown> {
    const answered = mockRequest(method, path, body)
    answered.catch(() => {})
    await vi.runAllTimersAsync()
    return answered
  }

  it('passes each test case of a draft waiting for approval, as a run would show it, and saves nothing', async () => {
    const drafted = (await answer('POST', '/api/scenarios/drafts', { goal: 'Check the lab hostname', mode: 'write' })) as SavedDraft

    const trial = (await answer('POST', `/api/scenarios/${drafted.scenario_id}/trial`)) as ScenarioTrial

    expect(trial).toMatchObject({ scenario_id: drafted.scenario_id, passed: true, error: null, cleanup_status: 'verified' })
    expect(trial.test_cases.map((testCase) => [testCase.test_case_id, testCase.result])).toEqual([['tc-lab-hostname', 'pass']])
    expect(trial.test_cases[0]!.actual_outcome).toMatch(/^Step 1 of 2, in target trial-mock-linux-target-1: grep -q/)
    const saved = (await answer('GET', `/api/scenarios/${drafted.scenario_id}`)) as SavedScenarioDetail
    expect(saved.approval.approval_status).toBe('pending_approval')
    // Each step's result, as the backend answers them (2.6.4).
    const written = saved.scenario!.test_cases[0]!.steps ?? []
    expect(trial.test_cases[0]!.steps?.map((step) => [step.number, step.command, step.result])).toEqual(
      written.map((step, index) => [index + 1, step.command, 'pass']),
    )
  })

  it('refuses a scenario that is not waiting for approval, and one that does not exist', async () => {
    const summaries = (await answer('GET', '/api/scenarios?approval_status=approved')) as ScenarioSummary[]
    const approved = summaries[0]!.scenario_id

    await expect(answer('POST', `/api/scenarios/${approved}/trial`)).rejects.toMatchObject({
      status: 409,
      detail: `Scenario ${approved} is approved; only a draft waiting for approval can be tried`,
    })
    await expect(answer('POST', '/api/scenarios/scn-nowhere/trial')).rejects.toMatchObject({ status: 404 })
  })
})

describe('Running a scenario with other settings (5.8.3) and several to compare (5.8.4)', () => {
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

  async function runCount(): Promise<number> {
    return ((await answer('GET', '/api/runs')) as RunSummary[]).length
  }

  it("records the profile and replicas a run is given, and keeps the scenario's other settings", async () => {
    const created = (await answer('POST', '/api/scenarios/scn-a/runs', { profile: 'lab', replicas: 2 })) as RunSummary
    const run = (await answer('GET', `/api/runs/${created.run_id}`)) as RunDetail

    expect(run.environment_config).toEqual({ setting_1: 'value_a', setting_2: 'value_x', profile: 'lab', replicas: '2' })
    expect(run.test_cases.map(({ result, steps }) => [result, steps])).toEqual(run.test_cases.map(() => ['pending', null]))
  })

  it("records the scenario's own settings, or baseline and 1, for a run given none", async () => {
    const created = (await answer('POST', '/api/scenarios/scn-a/runs')) as RunSummary
    const run = (await answer('GET', `/api/runs/${created.run_id}`)) as RunDetail

    expect(run.target_template).toBe('linux-basic')
    expect([run.environment_config.profile, run.environment_config.replicas]).toEqual(['baseline', '1'])
  })

  it('builds a run given another target template as that one (1.8.1), as the backend records it', async () => {
    const created = (await answer('POST', '/api/scenarios/scn-a/runs', { target_template: 'linux-ssh' })) as RunSummary
    const run = (await answer('GET', `/api/runs/${created.run_id}`)) as RunDetail
    const runs = (await answer('GET', '/api/runs')) as RunSummary[]
    const scenario = (await answer('GET', '/api/scenarios/scn-a')) as SavedScenarioDetail

    expect([created.target_template, run.target_template]).toEqual(['linux-ssh', 'linux-ssh'])
    expect(runs.find((entry) => entry.run_id === created.run_id)?.target_template).toBe('linux-ssh')
    // The scenario keeps its own.
    expect(scenario.scenario.target_template).toBe('linux-basic')
  })

  it.each([
    [{ profile: 'staging' }, "body.profile: Input should be 'baseline', 'default' or 'lab'"],
    [{ replicas: 6 }, 'body.replicas: Input should be a whole number from 1 to 5'],
    [{ replicas: 1.5 }, 'body.replicas: Input should be a whole number from 1 to 5'],
    [
      { target_template: 'linux-hardened' },
      "body.target_template: Unknown target template 'linux-hardened'; expected one of: linux-basic, linux-ssh",
    ],
    [{ target_template: 3 }, 'body.target_template: Input should be a valid string'],
    [{ tool_image: 'alpine:3.20' }, 'body.tool_image: Extra inputs are not permitted'],
  ])("refuses %j as the backend's RunSettings does, and adds no run", async (body, detail) => {
    const before = await runCount()

    await expect(answer('POST', '/api/scenarios/scn-a/runs', body)).rejects.toMatchObject({ status: 422, detail })
    expect(await runCount()).toBe(before)
  })

  it('adds a pending run for each of the settings to compare, in their order', async () => {
    const before = await runCount()

    const created = (await answer('POST', '/api/scenarios/scn-b/runs/compare', {
      settings: [{ profile: 'baseline' }, { profile: 'lab', replicas: 3 }],
    })) as RunsToCompare

    expect(await runCount()).toBe(before + 2)
    const runs = await Promise.all(created.runs.map((run) => answer('GET', `/api/runs/${run.run_id}`) as Promise<RunDetail>))
    expect(runs.map((run) => [run.status, run.environment_config.profile, run.environment_config.replicas])).toEqual([
      ['pending', 'baseline', '1'],
      ['pending', 'lab', '3'],
    ])
  })

  it('compares a scenario on each target template: one profile on two templates is two environments', async () => {
    const created = (await answer('POST', '/api/scenarios/scn-b/runs/compare', {
      settings: [{ target_template: 'linux-basic' }, { target_template: 'linux-ssh' }],
    })) as RunsToCompare

    const runs = await Promise.all(created.runs.map((run) => answer('GET', `/api/runs/${run.run_id}`) as Promise<RunDetail>))
    expect(runs.map((run) => [run.target_template, run.environment_config.profile])).toEqual([
      ['linux-basic', 'baseline'],
      ['linux-ssh', 'baseline'],
    ])
  })

  it.each([
    [
      [{ profile: 'baseline' }, { profile: 'default' }],
      'Settings 1 and 2 give the same environment (linux-basic, the default profile with 1 target), so nothing was run.',
    ],
    [[{}, { profile: 'baseline', replicas: 1 }], 'Settings 1 and 2 give the same environment (linux-basic, the baseline profile'],
    [[{ target_template: 'linux-basic' }, {}], 'Settings 1 and 2 give the same environment (linux-basic, the baseline profile'],
    [
      [{ target_template: 'linux-ssh', profile: 'lab' }, {}, { target_template: 'linux-ssh', profile: 'lab' }],
      'Settings 1 and 3 give the same environment (linux-ssh, the lab profile',
    ],
    [[{}, { target_template: 'windows' }], "body.target_template: Unknown target template 'windows'"],
    [[{ profile: 'lab' }], 'settings: Give 2 to 4 settings to compare'],
  ])('refuses %j, and adds no run', async (settings, detail) => {
    const before = await runCount()

    const comparing = answer('POST', '/api/scenarios/scn-b/runs/compare', { settings })

    await expect(comparing).rejects.toMatchObject({ status: 422 })
    await expect(comparing).rejects.toHaveProperty('detail', expect.stringContaining(detail))
    expect(await runCount()).toBe(before)
  })

  it("refuses to run a scenario that isn't approved", async () => {
    const comparing = answer('POST', '/api/scenarios/scn-d/runs/compare', { settings: [{}, { profile: 'lab' }] })

    await expect(comparing).rejects.toMatchObject({ status: 409 })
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

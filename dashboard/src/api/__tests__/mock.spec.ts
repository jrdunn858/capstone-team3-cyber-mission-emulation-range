// Unit tests for mock mode's answers about the New scenario form (5.5.2): the format with its template
// list, the examples to start from, and the page names a scenario can't have as its ID. Each answers as
// the backend does (backend/tests/test_scenario_format_api.py and test_example_scenarios_api.py).
import { describe, expect, it } from 'vitest'

import { ApiError } from '@/api/client'
import { mockRequest } from '@/api/mock'
import type { ExampleScenario, ScenarioSchema } from '@/api/types'
import formatFile from '../../../../data/scenario.schema.json'
import aiCatalog from '../../../../data/ai/approved-templates.json'
import minimalBaseline from '../../../../data/examples/valid/minimal-baseline.json'

describe('GET /api/scenarios/schema', () => {
  it('is the format file with its template listed, and chosen since it is the only one', async () => {
    const served = (await mockRequest('GET', '/api/scenarios/schema')) as ScenarioSchema

    expect(served.properties?.target_template?.enum).toEqual(['linux-basic'])
    expect(served.properties?.target_template?.default).toBe('linux-basic')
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
      ...aiCatalog.templates.map((template) => `ai_template:${template.template_id}`),
    ])
    expect(examples[0]?.scenario).toEqual(minimalBaseline)
    expect(examples[3]?.scenario).toEqual(aiCatalog.templates[0]?.scenario)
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

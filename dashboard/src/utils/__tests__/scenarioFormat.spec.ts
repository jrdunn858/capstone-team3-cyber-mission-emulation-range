// Unit tests for how the New scenario form reads the scenario format (task 5.5.2): the target template
// list, the form filled from an example (toFormValue), and settings the format names (named-settings).
// The format is the repo's own, as the API serves it with its template list. The named settings use a
// stand-in copy of it, with profile and replicas named, until 2.6.1 names them in the format itself.
import { describe, expect, it } from 'vitest'

import type { ScenarioSchema, SchemaNode } from '@/api/types'
import {
  checkValue,
  emptyValue,
  isBlank,
  kindOf,
  locate,
  sentValue,
  settingPath,
  settingProblems,
  toFormValue,
  type NamedSettings,
} from '@/utils/scenarioFormat'
import formatFile from '../../../../data/scenario.schema.json'
import aiCatalog from '../../../../data/ai/approved-templates.json'

/** The format as GET /api/scenarios/schema serves it: the file, with its one template listed and chosen. */
const SERVED = structuredClone(formatFile) as ScenarioSchema
Object.assign(SERVED.properties!.target_template!, { enum: ['linux-basic'], default: 'linux-basic' })

/** Every example the API offers: the example files, then the AI catalog's templates. */
const exampleFiles = import.meta.glob<Record<string, unknown>>('../../../../data/examples/valid/*.json', {
  eager: true,
  import: 'default',
})
const EXAMPLES: [string, Record<string, unknown>][] = [
  ...Object.entries(exampleFiles),
  ...aiCatalog.templates.map((template): [string, Record<string, unknown>] => [template.template_id, template.scenario]),
]

/** The format with profile and replicas named, as 2.6.1 might name them, and other settings still allowed. */
const NAMED = structuredClone(SERVED)
NAMED.properties!.environment_config = {
  type: 'object',
  properties: {
    profile: { type: 'string', enum: ['baseline', 'default', 'lab'] },
    replicas: { type: 'string', pattern: '^[1-9][0-9]*$' },
  },
  additionalProperties: { type: 'string' },
}
const NAMED_SETTINGS = NAMED.properties!.environment_config as SchemaNode

/** A scenario as Save sends it, valid in both formats. */
function scenario(overrides: Record<string, unknown> = {}): Record<string, unknown> {
  return { ...structuredClone(EXAMPLES[0]![1]), ...overrides }
}

describe('the target template', () => {
  it('is a choice of the listed templates, starting with the only one chosen', () => {
    expect(kindOf(SERVED, SERVED.properties!.target_template)).toBe('choice')
    expect((emptyValue(SERVED, SERVED) as Record<string, unknown>).target_template).toBe('linux-basic')
  })

  it("refuses a template that isn't listed, at its field", () => {
    const problems = checkValue(SERVED, scenario({ target_template: 'windows-unlisted-target' }))

    expect(problems.map(({ path, type }) => ({ path, type }))).toEqual([{ path: 'target_template', type: 'enum' }])
  })
})

describe('toFormValue', () => {
  it('fills the form so that Save sends each example just as it is written', () => {
    expect(EXAMPLES).toHaveLength(5)
    for (const [, example] of EXAMPLES) {
      const form = toFormValue(SERVED, SERVED, example)

      expect(sentValue(SERVED, SERVED, form, true)).toEqual(example)
      expect(checkValue(SERVED, sentValue(SERVED, SERVED, form, true))).toEqual([])
    }
  })

  it('starts a field the value lacks, or has the wrong kind of value for, as in the empty form', () => {
    expect(toFormValue(SERVED, SERVED, {})).toEqual(emptyValue(SERVED, SERVED))
    expect(toFormValue(SERVED, SERVED, 'not a scenario')).toEqual(emptyValue(SERVED, SERVED))

    const form = toFormValue(SERVED, SERVED, { scenario_name: 5, test_cases: 'none', environment_config: ['a'] }) as Record<
      string,
      unknown
    >
    expect(form.scenario_name).toBe('')
    // The format needs one test case, so one empty test case, as in the empty form.
    const oneEmptyTestCase = (emptyValue(SERVED, SERVED) as Record<string, unknown>).test_cases
    expect(form.test_cases).toEqual(oneEmptyTestCase)
    expect(form.environment_config).toEqual([])
    // A list with fewer items than the format needs gets empty ones too.
    expect((toFormValue(SERVED, SERVED, { test_cases: [] }) as Record<string, unknown>).test_cases).toEqual(oneEmptyTestCase)
  })

  it("leaves a template that isn't listed unchosen", () => {
    const form = toFormValue(SERVED, SERVED, scenario({ target_template: 'windows-unlisted-target' })) as Record<string, unknown>

    expect(form.target_template).toBeNull()
  })

  it("writes out a setting's value that isn't text", () => {
    const form = toFormValue(SERVED, SERVED, scenario({ environment_config: { replicas: 2 } })) as Record<string, unknown>

    expect(form.environment_config).toEqual([{ name: 'replicas', value: '2' }])
  })
})

describe('settings', () => {
  it('are named in each row, and each name is used once', () => {
    const settings = [
      { name: '', value: 'lab' },
      { name: 'profile', value: 'lab' },
      { name: 'profile', value: 'baseline' },
    ]
    const form = { ...(emptyValue(SERVED, SERVED) as Record<string, unknown>), environment_config: settings }

    expect(settingProblems(SERVED, form).map(({ path, type }) => ({ path, type }))).toEqual([
      { path: settingPath('environment_config', 0, 'name'), type: 'setting_name_missing' },
      { path: settingPath('environment_config', 2, 'name'), type: 'setting_name_repeated' },
    ])
  })
})

describe('named settings', () => {
  it("are drawn when the format names some settings and allows others, and not otherwise", () => {
    expect(kindOf(NAMED, NAMED_SETTINGS)).toBe('named-settings')
    // Today's format names none: rows only.
    expect(kindOf(SERVED, SERVED.properties!.environment_config)).toBe('settings')
    // Named fields with no others allowed are a group, such as the vulnerability.
    expect(kindOf(SERVED, SERVED.properties!.vulnerability)).toBe('group')
  })

  it('start with each named setting empty and no other rows', () => {
    const empty = emptyValue(NAMED, NAMED_SETTINGS) as NamedSettings

    expect(empty).toEqual({ named: { profile: null, replicas: '' }, rows: [] })
    expect(isBlank(NAMED, NAMED_SETTINGS, empty)).toBe(true)
    expect(isBlank(NAMED, NAMED_SETTINGS, { ...empty, rows: [{ name: 'a', value: 'b' }] })).toBe(false)
  })

  it('send the named settings and the rows as one object, leaving out a named one that is empty', () => {
    const settings: NamedSettings = {
      named: { profile: 'lab', replicas: '' },
      rows: [{ name: ' audit_logging ', value: ' enabled ' }],
    }

    expect(sentValue(NAMED, NAMED_SETTINGS, settings, true)).toEqual({ profile: 'lab', audit_logging: 'enabled' })
    expect(sentValue(NAMED, NAMED_SETTINGS, emptyValue(NAMED, NAMED_SETTINGS), true)).toEqual({})
    expect(sentValue(NAMED, NAMED_SETTINGS, emptyValue(NAMED, NAMED_SETTINGS), false)).toBeUndefined()
  })

  it("check each named setting by its own rule and any other as text, at the setting's path", () => {
    const problems = checkValue(
      NAMED,
      scenario({ environment_config: { profile: 'labs', replicas: 'two', audit: 5, other: 'fine' } }),
    )

    expect(problems.map(({ path, type }) => ({ path, type }))).toEqual([
      { path: 'environment_config.profile', type: 'enum' },
      { path: 'environment_config.replicas', type: 'string_pattern_mismatch' },
      { path: 'environment_config.audit', type: 'string_type' },
    ])
    expect(checkValue(NAMED, scenario({ environment_config: { profile: 'lab', replicas: '2' } }))).toEqual([])
  })

  it('keep a row from taking the name of a named setting, which has its own field', () => {
    const form = {
      ...(emptyValue(NAMED, NAMED) as Record<string, unknown>),
      environment_config: { named: { profile: 'lab', replicas: '' }, rows: [{ name: 'profile', value: 'baseline' }] },
    }

    expect(settingProblems(NAMED, form).map(({ path, type }) => ({ path, type }))).toEqual([
      { path: settingPath('environment_config', 0, 'name'), type: 'setting_name_named' },
    ])
  })

  it("show a problem with a named setting under its field, and one with another setting under its row's value", () => {
    const form = toFormValue(NAMED, NAMED, scenario({ environment_config: { profile: 'lab', audit_logging: 'x' } }))

    expect(locate(NAMED, form, 'environment_config.profile')).toBe('environment_config.profile')
    expect(locate(NAMED, form, 'environment_config.audit_logging')).toBe(settingPath('environment_config', 0, 'value'))
    expect(locate(NAMED, form, 'environment_config.missing')).toBe('environment_config')
  })

  it('fill from a scenario with its named settings as fields and the others as rows, and send it back as it was', () => {
    const example = EXAMPLES.find(([path]) => path.endsWith('multi-step-audit.json'))![1]
    const form = toFormValue(NAMED, NAMED, example) as Record<string, unknown>

    expect(form.environment_config).toEqual({
      named: { profile: 'lab', replicas: '' },
      rows: [{ name: 'audit_logging', value: 'enabled' }],
    })
    expect(sentValue(NAMED, NAMED, form, true)).toEqual(example)
  })
})

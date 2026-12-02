// Unit tests for how the New scenario form reads the scenario format (task 5.5.2): the target template
// list, the form filled from an example (toFormValue), settings the format names (named-settings) and
// a test case's steps (2.6.1). The format is the repo's own, as the API serves it with its template list.
import { describe, expect, it } from 'vitest'

import type { ScenarioSchema, SchemaNode } from '@/api/types'
import {
  checkValue,
  emptyValue,
  isBlank,
  kindOf,
  locate,
  requires,
  resolve,
  sentValue,
  settingPath,
  settingProblems,
  toFormValue,
  type NamedSettings,
} from '@/utils/scenarioFormat'
import formatFile from '../../../../data/scenario.schema.json'
import aiCatalog from '../../../../data/ai/approved-templates.json'

/** The format as GET /api/scenarios/schema serves it with one template: listed and chosen. */
const SERVED = structuredClone(formatFile) as ScenarioSchema
Object.assign(SERVED.properties!.target_template!, { enum: ['linux-basic'], default: 'linux-basic' })

/** The format as it's served with the target types there are now (1.8.1): both listed, none chosen. */
const SERVED_NOW = structuredClone(formatFile) as ScenarioSchema
Object.assign(SERVED_NOW.properties!.target_template!, { enum: ['linux-basic', 'linux-ssh'] })

/** The environment settings: profile and replicas named, other settings allowed as text. */
const SETTINGS = SERVED.properties!.environment_config as SchemaNode

/** A test case, its steps, and one step. */
const TEST_CASE: SchemaNode = { $ref: '#/$defs/test_case' }
const STEPS = resolve(SERVED, TEST_CASE)!.properties!.steps as SchemaNode
const STEP = resolve(SERVED, STEPS)!.items as SchemaNode

/** Every example the API offers: the example files, then the AI catalog's templates. */
const exampleFiles = import.meta.glob<Record<string, unknown>>('../../../../data/examples/valid/*.json', {
  eager: true,
  import: 'default',
})
const EXAMPLES: [string, Record<string, unknown>][] = [
  ...Object.entries(exampleFiles),
  ...aiCatalog.templates.map((template): [string, Record<string, unknown>] => [template.template_id, template.scenario]),
]

/** A scenario as Save sends it. */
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

  it('starts with none chosen when more than one is listed, so the user picks', () => {
    expect((emptyValue(SERVED_NOW, SERVED_NOW) as Record<string, unknown>).target_template).toBeNull()
  })
})

describe('toFormValue', () => {
  it('fills the form so that Save sends each example just as it is written', () => {
    // Four example files (tool-network-check, 2.6.2, with a tool image and steps that run in it;
    // ssh-password-auth, 1.8.5, on linux-ssh) and the AI catalog's two templates.
    expect(EXAMPLES).toHaveLength(6)
    for (const [, example] of EXAMPLES) {
      const form = toFormValue(SERVED_NOW, SERVED_NOW, example)

      expect(sentValue(SERVED_NOW, SERVED_NOW, form, true)).toEqual(example)
      expect(checkValue(SERVED_NOW, sentValue(SERVED_NOW, SERVED_NOW, form, true))).toEqual([])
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
    expect(form.environment_config).toEqual({ named: { profile: null, replicas: null, tool_image: '' }, rows: [] })
    // A list with fewer items than the format needs gets empty ones too.
    expect((toFormValue(SERVED, SERVED, { test_cases: [] }) as Record<string, unknown>).test_cases).toEqual(oneEmptyTestCase)
  })

  it("leaves a template that isn't listed unchosen", () => {
    const form = toFormValue(SERVED, SERVED, scenario({ target_template: 'windows-unlisted-target' })) as Record<string, unknown>

    expect(form.target_template).toBeNull()
  })

  it("writes out a setting's value that isn't text", () => {
    const form = toFormValue(SERVED, SERVED, scenario({ environment_config: { audit: 2 } })) as Record<string, unknown>

    expect(form.environment_config).toEqual({
      named: { profile: null, replicas: null, tool_image: '' },
      rows: [{ name: 'audit', value: '2' }],
    })
  })
})

describe('settings', () => {
  it('are named in each row, and each name is used once', () => {
    const settings: NamedSettings = {
      named: { profile: null, replicas: null },
      rows: [
        { name: '', value: 'on' },
        { name: 'audit', value: 'on' },
        { name: 'audit', value: 'off' },
      ],
    }
    const form = { ...(emptyValue(SERVED, SERVED) as Record<string, unknown>), environment_config: settings }

    expect(settingProblems(SERVED, form).map(({ path, type }) => ({ path, type }))).toEqual([
      { path: settingPath('environment_config', 0, 'name'), type: 'setting_name_missing' },
      { path: settingPath('environment_config', 2, 'name'), type: 'setting_name_repeated' },
    ])
  })
})

describe('named settings', () => {
  it('are drawn because the format names profile and replicas, each a choice of its values, and allows others', () => {
    expect(kindOf(SERVED, SETTINGS)).toBe('named-settings')
    expect(kindOf(SERVED, resolve(SERVED, SETTINGS)!.properties!.profile)).toBe('choice')
    expect(kindOf(SERVED, resolve(SERVED, SETTINGS)!.properties!.replicas)).toBe('choice')
    // Named fields with no others allowed are a group, such as the vulnerability.
    expect(kindOf(SERVED, SERVED.properties!.vulnerability)).toBe('group')
  })

  it('start with each named setting unchosen or empty and no other rows', () => {
    const empty = emptyValue(SERVED, SETTINGS) as NamedSettings

    expect(empty).toEqual({ named: { profile: null, replicas: null, tool_image: '' }, rows: [] })
    expect(isBlank(SERVED, SETTINGS, empty)).toBe(true)
    expect(isBlank(SERVED, SETTINGS, { ...empty, rows: [{ name: 'a', value: 'b' }] })).toBe(false)
  })

  it('send the named settings and the rows as one object, leaving out a named one that is empty', () => {
    const settings: NamedSettings = {
      named: { profile: 'lab', replicas: null },
      rows: [{ name: ' audit_logging ', value: ' enabled ' }],
    }

    expect(sentValue(SERVED, SETTINGS, settings, true)).toEqual({ profile: 'lab', audit_logging: 'enabled' })
    expect(sentValue(SERVED, SETTINGS, emptyValue(SERVED, SETTINGS), true)).toEqual({})
    expect(sentValue(SERVED, SETTINGS, emptyValue(SERVED, SETTINGS), false)).toBeUndefined()
  })

  it("check each named setting by its own rule and any other as text, at the setting's path", () => {
    const problems = checkValue(
      SERVED,
      scenario({ environment_config: { profile: 'labs', replicas: 'two', audit: 5, other: 'fine' } }),
    )

    expect(problems.map(({ path, type }) => ({ path, type }))).toEqual([
      { path: 'environment_config.profile', type: 'enum' },
      { path: 'environment_config.replicas', type: 'enum' },
      { path: 'environment_config.audit', type: 'string_type' },
    ])
    expect(checkValue(SERVED, scenario({ environment_config: { profile: 'lab', replicas: '5' } }))).toEqual([])
    expect(
      checkValue(SERVED, scenario({ environment_config: { replicas: '6' } })).map(({ path, type }) => ({ path, type })),
    ).toEqual([{ path: 'environment_config.replicas', type: 'enum' }])
  })

  it('keep a row from taking the name of a named setting, which has its own field', () => {
    const form = {
      ...(emptyValue(SERVED, SERVED) as Record<string, unknown>),
      environment_config: { named: { profile: 'lab', replicas: null }, rows: [{ name: 'profile', value: 'baseline' }] },
    }

    expect(settingProblems(SERVED, form).map(({ path, type }) => ({ path, type }))).toEqual([
      { path: settingPath('environment_config', 0, 'name'), type: 'setting_name_named' },
    ])
  })

  it("show a problem with a named setting under its field, and one with another setting under its row's value", () => {
    const form = toFormValue(SERVED, SERVED, scenario({ environment_config: { profile: 'lab', audit_logging: 'x' } }))

    expect(locate(SERVED, form, 'environment_config.profile')).toBe('environment_config.profile')
    expect(locate(SERVED, form, 'environment_config.audit_logging')).toBe(settingPath('environment_config', 0, 'value'))
    expect(locate(SERVED, form, 'environment_config.missing')).toBe('environment_config')
  })

  it('fill from a scenario with its named settings as fields and the others as rows, and send it back as it was', () => {
    const example = EXAMPLES.find(([path]) => path.endsWith('multi-step-audit.json'))![1]
    const form = toFormValue(SERVED, SERVED, example) as Record<string, unknown>

    expect(form.environment_config).toEqual({
      named: { profile: 'lab', replicas: null, tool_image: '' },
      rows: [{ name: 'audit_logging', value: 'enabled' }],
    })
    expect(sentValue(SERVED, SERVED, form, true)).toEqual(example)
  })
})

describe('the tool container (2.6.2)', () => {
  const TOOL_IMAGE = resolve(SERVED, SETTINGS)!.properties!.tool_image as SchemaNode
  const problemsWith = (environment_config: Record<string, unknown>) =>
    checkValue(SERVED, scenario({ environment_config })).map(({ path, type, message }) => ({ path, type, message }))

  it('has a tool image setting: text that must be a Docker image name, which is left out when empty', () => {
    expect(kindOf(SERVED, TOOL_IMAGE)).toBe('text')
    expect(requires(SERVED, SETTINGS, 'tool_image')).toBe(false)

    const settings: NamedSettings = { named: { profile: null, replicas: null, tool_image: '' }, rows: [] }
    expect(sentValue(SERVED, SETTINGS, settings, true)).toEqual({})
    settings.named.tool_image = ' nicolaka/netshoot:v0.13 '
    expect(sentValue(SERVED, SETTINGS, settings, true)).toEqual({ tool_image: 'nicolaka/netshoot:v0.13' })
  })

  it('takes any Docker image name, and says in words what one is when it gets something else', () => {
    for (const image of ['alpine', 'alpine:3.20', 'ghcr.io/owner/tool:1.0', 'localhost:5000/tools/scan', `alpine@sha256:${'a'.repeat(64)}`]) {
      expect(problemsWith({ tool_image: image }), image).toEqual([])
    }
    for (const image of ['Alpine:3.20', 'alpine:', '-h', 'alpine;id', 'alpine 3.20', 'foo//bar']) {
      expect(problemsWith({ tool_image: image }), image).toEqual([
        {
          path: 'environment_config.tool_image',
          type: 'string_pattern_mismatch',
          message:
            'A Docker image name, such as alpine:3.20 or ghcr.io/owner/tool:1.0: lowercase letters and numbers, ' +
            'with an optional registry, tag and digest, and no spaces.',
        },
      ])
    }
  })

  it('gives each step an optional choice of where it runs, empty meaning the target', () => {
    const runIn = resolve(SERVED, STEP)!.properties!.run_in as SchemaNode

    expect(kindOf(SERVED, runIn)).toBe('choice')
    expect(resolve(SERVED, runIn)!.enum).toEqual(['target', 'tool'])
    expect((emptyValue(SERVED, STEP) as Record<string, unknown>).run_in).toBeNull()
    expect(requires(SERVED, STEP, 'run_in')).toBe(false)
  })

  it("fills a step that doesn't say where it runs as unchosen, so Save sends it back without run_in", () => {
    const steps = [{ action_type: 'CLI_COMMAND', command: 'true', expected_exit_code: 0 }]
    const value = scenario({ test_cases: [{ test_case_id: 'tc-01', action: 'a', expected_outcome: 'b', steps }] })
    const form = toFormValue(SERVED, SERVED, value) as Record<string, unknown>

    expect(sentValue(SERVED, SERVED, form, true)).toEqual(value)
  })
})

describe('steps (2.6.1)', () => {
  it('are an optional list, and a new step is a command that has to exit with 0', () => {
    expect(kindOf(SERVED, STEPS)).toBe('list')
    expect(requires(SERVED, TEST_CASE, 'steps')).toBe(false)
    expect((emptyValue(SERVED, TEST_CASE) as Record<string, unknown>).steps).toEqual([])
    expect(kindOf(SERVED, STEP)).toBe('group')
    expect(emptyValue(SERVED, STEP)).toEqual({
      action_type: 'CLI_COMMAND',
      command: '',
      expected_exit_code: 0,
      expected_output: '',
      timeout_seconds: null,
      run_in: null,
    })
  })

  it("leave out a test case's steps when it has none, and a step's optional fields when they're empty", () => {
    const testCase = { test_case_id: 'tc-01', action: 'a', expected_outcome: 'b', steps: [] }
    expect(sentValue(SERVED, TEST_CASE, testCase, true)).toEqual({ test_case_id: 'tc-01', action: 'a', expected_outcome: 'b' })

    const step = { ...(emptyValue(SERVED, STEP) as Record<string, unknown>), command: ' test -d /target-data ' }
    expect(sentValue(SERVED, STEP, step, true)).toEqual({
      action_type: 'CLI_COMMAND',
      command: 'test -d /target-data',
      expected_exit_code: 0,
    })
    // Where it runs (2.6.2) is sent once it's chosen.
    expect(sentValue(SERVED, STEP, { ...step, run_in: 'tool' }, true)).toEqual({
      action_type: 'CLI_COMMAND',
      command: 'test -d /target-data',
      expected_exit_code: 0,
      run_in: 'tool',
    })
  })

  it("check each step's fields at their own paths, as the API names them", () => {
    const steps = [
      { action_type: 'CLI_COMMAND', command: ' ', expected_exit_code: 256 },
      { action_type: 'SHELL', command: 'true', expected_exit_code: 0, timeout_seconds: 601 },
      { action_type: 'CLI_COMMAND', command: 'true' },
    ]
    const testCases = [{ test_case_id: 'tc-01', action: 'a', expected_outcome: 'b', steps }]

    expect(checkValue(SERVED, scenario({ test_cases: testCases })).map(({ path, type }) => ({ path, type }))).toEqual([
      { path: 'test_cases[0].steps[0].command', type: 'string_pattern_mismatch' },
      { path: 'test_cases[0].steps[0].expected_exit_code', type: 'less_than_equal' },
      { path: 'test_cases[0].steps[1].action_type', type: 'enum' },
      { path: 'test_cases[0].steps[1].timeout_seconds', type: 'less_than_equal' },
      { path: 'test_cases[0].steps[2].expected_exit_code', type: 'missing' },
    ])
  })

  it('show a problem with a step as a whole on the step, and one with its field on that field', () => {
    const steps = [{ action_type: 'CLI_COMMAND', command: 'true', expected_exit_code: 0 }]
    const form = toFormValue(SERVED, SERVED, scenario({ test_cases: [{ test_case_id: 'tc-01', action: 'a', expected_outcome: 'b', steps }] }))

    expect(locate(SERVED, form, 'test_cases[0].steps[0].command')).toBe('test_cases[0].steps[0].command')
    expect(locate(SERVED, form, 'test_cases[0].steps[0].not_a_field')).toBe('test_cases[0].steps[0]')
  })
})

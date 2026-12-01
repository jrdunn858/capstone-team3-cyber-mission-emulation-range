// The scenario format, read for the New scenario form (task 5.5.2).
//
// The form is drawn from the scenario format the API serves (GET /api/scenarios/schema): the JSON
// Schema in data/scenario.schema.json that saving a scenario checks it against. These plain functions
// read that format: what kind of field each part of it is, the empty form, the form filled from a
// scenario (to start from an example), what's sent when the form is saved, and the format's rules,
// checked in the browser as the operator types. Mock mode's save (api/mock.ts) checks with the same
// functions, so both modes agree.
//
// Paths name fields the way the API's errors do (FieldError.path): "scenario_id",
// "vulnerability.name", "test_cases[0].action", and "environment_config.profile" for one setting.
// locate() turns such a path into the field the form shows it under.
//
// The form draws the parts of JSON Schema the format uses, numbers and fixed lists of choices among
// them (2.6.1's steps and named settings), plus yes or no. A part that needs anything else is
// "unsupported": the form says it can't fill it in yet, and leaves it out.

import type { FieldError, ScenarioSchema, SchemaNode } from '@/api/types'

/**
 * How a part of the format is drawn.
 *
 * - group: an object with named fields, e.g. the vulnerability, or a test case.
 * - list: an array, e.g. the test cases, with Add and Remove.
 * - settings: an object of names and text values, e.g. the environment settings.
 * - named-settings: settings where the format names some, each with its own rules (a profile with its
 *   allowed values, say), and allows others: the named ones are fields, the others rows as for settings.
 * - text, integer (a whole number), number, choice (one of a fixed list), yes-no.
 * - fixed: a value the format fixes (const), e.g. the format version. Sent, not shown.
 * - unsupported: anything else. Shown as a note, and left out.
 */
export type FieldKind =
  | 'group'
  | 'list'
  | 'settings'
  | 'named-settings'
  | 'text'
  | 'integer'
  | 'number'
  | 'choice'
  | 'yes-no'
  | 'fixed'
  | 'unsupported'

/**
 * One setting as the form edits it. Settings are edited as a list of rows, so a name can be empty or
 * repeated while it's being typed. What's sent is an object of names and values.
 */
export interface SettingRow {
  name: string
  value: string
}

/**
 * Named settings as the form edits them: a value for each setting the format names, as its own field,
 * and rows for any others, as for settings. What's sent is one object of names and values.
 */
export interface NamedSettings {
  named: Record<string, unknown>
  rows: SettingRow[]
}

/** Keywords that change what a part can hold. The form can't draw a part that uses any of them. */
const SHAPING_KEYWORDS = [
  'oneOf',
  'anyOf',
  'allOf',
  'not',
  'if',
  'then',
  'else',
  'dependentSchemas',
  'dependentRequired',
  'patternProperties',
  'propertyNames',
  'prefixItems',
  'contains',
  'unevaluatedProperties',
  'unevaluatedItems',
]

/** What a reference can add to the part it points to: its wording, never its rules. */
const ANNOTATIONS = ['title', 'description', 'examples', 'default']

/** The patterns the format uses, in words. Any other pattern is shown as it is. */
const PATTERN_WORDS: Record<string, string> = {
  '^[A-Za-z0-9][A-Za-z0-9._-]*$':
    'Start with a letter or number, then use only letters, numbers, dots, dashes and underscores (no spaces).',
  '\\S': "Can't be only spaces.",
  // A tool image (2.6.2): a Docker image name.
  '^(?:[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?(?:\\.[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)*(?::[0-9]+)?/)?[a-z0-9]+(?:(?:[._]|__|-+)[a-z0-9]+)*(?:/[a-z0-9]+(?:(?:[._]|__|-+)[a-z0-9]+)*)*(?::[A-Za-z0-9_][A-Za-z0-9_.-]{0,127})?(?:@sha256:[a-f0-9]{64})?$':
    'A Docker image name, such as alpine:3.20 or ghcr.io/owner/tool:1.0: lowercase letters and numbers, ' +
    'with an optional registry, tag and digest, and no spaces.',
}

function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

/** A named-settings value as the form keeps it, or an empty one when it isn't one. */
function asNamedSettings(value: unknown): NamedSettings {
  if (isObject(value) && isObject(value.named) && Array.isArray(value.rows)) return value as unknown as NamedSettings
  return { named: {}, rows: [] }
}

/** A setting's value as a row shows it: settings are text, so anything else is written out. */
function settingText(value: unknown): string {
  return typeof value === 'string' ? value : JSON.stringify(value)
}

/** The field a path starts with, of a group's fields: the longest that fits, so "a_b.c" isn't read as "a". */
function leadingField(fields: [string, SchemaNode][], path: string): string | undefined {
  return fields
    .map(([name]) => name)
    .filter((name) => path === name || path.startsWith(`${name}.`) || path.startsWith(`${name}[`))
    .sort((a, b) => b.length - a.length)[0]
}

/** A field's path inside its group or list, as the API's errors name it: "a.b", "a[0]". */
export function joinPath(path: string, key: string | number): string {
  if (typeof key === 'number') return `${path}[${key}]`
  return path ? `${path}.${key}` : key
}

/** The path to one setting's name or value, which only the form uses: settings are named by name in the API's paths. */
export function settingPath(path: string, index: number, part: 'name' | 'value'): string {
  return `${path}[${index}].${part}`
}

/**
 * The part of the format a $ref points to, e.g. "#/$defs/test_case", or the part itself. Only
 * references inside the format are followed. Undefined when a reference can't be followed.
 */
export function resolve(root: ScenarioSchema, node: SchemaNode | undefined): SchemaNode | undefined {
  let part = node
  const wording: Record<string, unknown> = {}
  for (let hops = 0; part?.$ref !== undefined; hops += 1) {
    for (const key of ANNOTATIONS) {
      if (part[key] !== undefined && wording[key] === undefined) wording[key] = part[key]
    }
    if (hops === 10 || !part.$ref.startsWith('#/')) return undefined
    part = pointer(root, part.$ref.slice(2))
  }
  return part && { ...part, ...wording }
}

/** The part at a JSON Pointer inside the format, e.g. "$defs/test_case". */
function pointer(root: ScenarioSchema, path: string): SchemaNode | undefined {
  let target: unknown = root
  for (const token of path.split('/')) {
    const key = token.replace(/~1/g, '/').replace(/~0/g, '~')
    if (!isObject(target) || !Object.hasOwn(target, key)) return undefined
    target = target[key]
  }
  return isObject(target) ? (target as SchemaNode) : undefined
}

/** How a part of the format is drawn (see FieldKind). */
export function kindOf(root: ScenarioSchema, node: SchemaNode | undefined): FieldKind {
  const part = resolve(root, node)
  if (!part || SHAPING_KEYWORDS.some((keyword) => keyword in part)) return 'unsupported'
  if ('const' in part) return 'fixed'
  if (part.enum !== undefined) {
    const choices = part.enum
    const simple =
      Array.isArray(choices) &&
      choices.length > 0 &&
      choices.every((choice) => typeof choice === 'string' || typeof choice === 'number')
    return simple ? 'choice' : 'unsupported'
  }
  switch (part.type) {
    case 'object': {
      // Other names allowed, each with a text value: settings, with the named ones as fields if any.
      const others = isObject(part.additionalProperties) && kindOf(root, part.additionalProperties) === 'text'
      if (isObject(part.properties)) return others ? 'named-settings' : 'group'
      return others ? 'settings' : 'unsupported'
    }
    case 'array':
      return isObject(part.items) && kindOf(root, part.items) !== 'unsupported' ? 'list' : 'unsupported'
    case 'string':
      return 'text'
    case 'integer':
      return 'integer'
    case 'number':
      return 'number'
    case 'boolean':
      return 'yes-no'
    default:
      return 'unsupported'
  }
}

/** A group's fields, in the format's order. */
export function fieldsOf(root: ScenarioSchema, node: SchemaNode | undefined): [string, SchemaNode][] {
  const properties = resolve(root, node)?.properties
  return isObject(properties) ? Object.entries(properties) : []
}

/** Whether a group requires one of its fields. */
export function requires(root: ScenarioSchema, node: SchemaNode | undefined, name: string): boolean {
  const required = resolve(root, node)?.required
  return Array.isArray(required) && required.includes(name)
}

/**
 * The empty form for a part of the format: empty text, no number or choice, unticked, no settings,
 * and as many empty items as a list needs (minItems), so a scenario starts with one test case. A
 * field with a default starts with it.
 */
export function emptyValue(root: ScenarioSchema, node: SchemaNode | undefined): unknown {
  const part = resolve(root, node)
  switch (kindOf(root, node)) {
    case 'fixed':
      return structuredClone(part?.const)
    case 'group':
      return Object.fromEntries(fieldsOf(root, node).map(([name, child]) => [name, emptyValue(root, child)]))
    case 'list':
      return Array.from({ length: Math.max(0, part?.minItems ?? 0) }, () => emptyValue(root, part?.items))
    case 'settings':
      return []
    case 'named-settings':
      return {
        named: Object.fromEntries(fieldsOf(root, node).map(([name, child]) => [name, emptyValue(root, child)])),
        rows: [],
      } satisfies NamedSettings
    case 'text':
      return typeof part?.default === 'string' ? part.default : ''
    case 'integer':
    case 'number':
      return typeof part?.default === 'number' ? part.default : null
    case 'choice':
      return part?.enum?.includes(part.default) ? part.default : null
    case 'yes-no':
      return typeof part?.default === 'boolean' ? part.default : false
    case 'unsupported':
      return undefined
  }
}

/**
 * The form filled from a value in the format's shape, such as an example scenario: the opposite of
 * sentValue, so the operator can start from it. A field the value doesn't have, or has as the wrong
 * kind of value, starts as in the empty form. A choice that isn't one of the format's starts unchosen,
 * and a part the form can't draw is left out, as it would be from the empty form.
 */
export function toFormValue(root: ScenarioSchema, node: SchemaNode | undefined, value: unknown): unknown {
  const part = resolve(root, node)
  switch (kindOf(root, node)) {
    case 'fixed':
      return structuredClone(part?.const)
    case 'group': {
      const object = isObject(value) ? value : {}
      return Object.fromEntries(fieldsOf(root, node).map(([name, child]) => [name, toFormValue(root, child, object[name])]))
    }
    case 'list': {
      if (!Array.isArray(value)) return emptyValue(root, node)
      const items = value.map((item) => toFormValue(root, part?.items, item))
      // As many items as the format needs, as in the empty form.
      while (items.length < (part?.minItems ?? 0)) items.push(emptyValue(root, part?.items))
      return items
    }
    case 'settings':
      return isObject(value) ? Object.entries(value).map(([name, setting]) => ({ name, value: settingText(setting) })) : []
    case 'named-settings': {
      const object = isObject(value) ? value : {}
      const fields = fieldsOf(root, node)
      const named = new Set(fields.map(([name]) => name))
      return {
        named: Object.fromEntries(fields.map(([name, child]) => [name, toFormValue(root, child, object[name])])),
        rows: Object.entries(object)
          .filter(([name]) => !named.has(name))
          .map(([name, setting]) => ({ name, value: settingText(setting) })),
      } satisfies NamedSettings
    }
    case 'text':
      return typeof value === 'string' ? value : emptyValue(root, node)
    case 'integer':
    case 'number':
      return typeof value === 'number' && Number.isFinite(value) ? value : emptyValue(root, node)
    case 'choice':
      if (value === undefined) return emptyValue(root, node)
      return part?.enum?.includes(value) ? value : null
    case 'yes-no':
      return typeof value === 'boolean' ? value : emptyValue(root, node)
    case 'unsupported':
      return undefined
  }
}

/** Whether nothing has been filled in: every text empty, no number or choice, no item and no setting. */
export function isBlank(root: ScenarioSchema, node: SchemaNode | undefined, value: unknown): boolean {
  switch (kindOf(root, node)) {
    case 'group':
      return fieldsOf(root, node).every(([name, child]) => isBlank(root, child, isObject(value) ? value[name] : undefined))
    case 'list':
    case 'settings':
      return !Array.isArray(value) || value.length === 0
    case 'named-settings': {
      const settings = asNamedSettings(value)
      return (
        settings.rows.length === 0 &&
        fieldsOf(root, node).every(([name, child]) => isBlank(root, child, settings.named[name]))
      )
    }
    case 'text':
      return typeof value !== 'string' || value.trim() === ''
    case 'integer':
    case 'number':
    case 'choice':
      return value === null || value === undefined
    case 'yes-no':
      return value !== true
    default:
      return true
  }
}

/**
 * What's sent for a value of the form, in the format's shape. Spaces at either end of each text are
 * removed, settings become an object of names and values, and an optional field that's empty is left
 * out (undefined): the format refuses null, and an empty text where one is set, for an optional field.
 * A required field that's empty is sent empty, so the check finds it.
 */
export function sentValue(root: ScenarioSchema, node: SchemaNode | undefined, value: unknown, required: boolean): unknown {
  const part = resolve(root, node)
  switch (kindOf(root, node)) {
    case 'fixed':
      return structuredClone(part?.const)
    case 'text': {
      const text = typeof value === 'string' ? value.trim() : ''
      return text === '' && !required ? undefined : text
    }
    case 'integer':
    case 'number':
    case 'choice':
      return value === null || value === undefined ? (required ? null : undefined) : value
    case 'yes-no':
      return value === true
    case 'settings': {
      const rows = Array.isArray(value) ? (value as SettingRow[]) : []
      if (rows.length === 0 && !required) return undefined
      return Object.fromEntries(rows.map((row) => [row.name.trim(), row.value.trim()]))
    }
    case 'named-settings': {
      const settings = asNamedSettings(value)
      if (!required && isBlank(root, node, settings)) return undefined
      const sent: Record<string, unknown> = {}
      for (const [name, child] of fieldsOf(root, node)) {
        const childValue = sentValue(root, child, settings.named[name], requires(root, node, name))
        if (childValue !== undefined) sent[name] = childValue
      }
      // A row named like a named setting replaces it here, but settingProblems stops it being saved.
      for (const row of settings.rows) sent[row.name.trim()] = row.value.trim()
      return sent
    }
    case 'list': {
      const items = Array.isArray(value) ? value : []
      if (items.length === 0 && !required) return undefined
      return items.map((item) => sentValue(root, part?.items, item, true))
    }
    case 'group': {
      if (!required && isBlank(root, node, value)) return undefined
      const sent: Record<string, unknown> = {}
      for (const [name, child] of fieldsOf(root, node)) {
        const childValue = sentValue(root, child, isObject(value) ? value[name] : undefined, requires(root, node, name))
        if (childValue !== undefined) sent[name] = childValue
      }
      return sent
    }
    case 'unsupported':
      return undefined
  }
}

/** A text's length as the backend counts it: by character, so an emoji counts as one. */
function textLength(text: string): number {
  return [...text].length
}

function plural(count: number, word: string): string {
  return `${count} ${word}${count === 1 ? '' : 's'}`
}

/**
 * Check a scenario in the format's shape (what's sent, or a request body in mock mode) against the
 * format's rules, and return one problem per field, with the path the API's errors would give it and a
 * type like the backend's. An empty array means the format's rules all pass.
 *
 * Rules that aren't in the format, such as test case IDs having to differ, are checked by
 * repeatedTestCaseIds. Keywords the form doesn't check (format or multipleOf, for example) are left
 * to the backend, whose answer the form shows under the field too.
 */
export function checkValue(root: ScenarioSchema, value: unknown): FieldError[] {
  const problems: FieldError[] = []
  check(root, root, value, '', true, problems)
  return problems
}

function check(
  root: ScenarioSchema,
  node: SchemaNode | undefined,
  value: unknown,
  path: string,
  required: boolean,
  problems: FieldError[],
): void {
  const problem = (message: string, type: string) => problems.push({ path: path || '<root>', message, type })
  const part = resolve(root, node)
  const kind = kindOf(root, node)
  if (value === undefined) {
    if (!required) return
    if (kind === 'unsupported') problem("Required, but this form can't fill it in yet.", 'unsupported')
    else problem('Required.', 'missing')
    return
  }
  switch (kind) {
    case 'unsupported':
      return
    case 'fixed':
      if (JSON.stringify(value) !== JSON.stringify(part?.const)) problem(`Must be ${JSON.stringify(part?.const)}.`, 'literal_error')
      return
    case 'text': {
      if (typeof value !== 'string') return void problem('Must be text.', 'string_type')
      const length = textLength(value)
      if (length === 0 && required && (part?.minLength ?? 0) > 0) return void problem('Required.', 'missing')
      if (part?.minLength !== undefined && length < part.minLength) {
        return void problem(`At least ${plural(part.minLength, 'character')}.`, 'string_too_short')
      }
      if (part?.maxLength !== undefined && length > part.maxLength) {
        return void problem(`At most ${plural(part.maxLength, 'character')} (this has ${length}).`, 'string_too_long')
      }
      if (part?.pattern !== undefined && !matches(part.pattern, value)) {
        problem(PATTERN_WORDS[part.pattern] ?? `Doesn't match the pattern ${part.pattern}.`, 'string_pattern_mismatch')
      }
      return
    }
    case 'integer':
    case 'number': {
      if (value === null) return void (required && problem('Required.', 'missing'))
      if (typeof value !== 'number' || !Number.isFinite(value)) return void problem('Must be a number.', 'float_type')
      if (kind === 'integer' && !Number.isInteger(value)) return void problem('Must be a whole number.', 'int_type')
      if (part?.minimum !== undefined && value < part.minimum) problem(`At least ${part.minimum}.`, 'greater_than_equal')
      else if (part?.maximum !== undefined && value > part.maximum) problem(`At most ${part.maximum}.`, 'less_than_equal')
      return
    }
    case 'choice':
      if (value === null) return void (required && problem('Required.', 'missing'))
      if (!part?.enum?.includes(value)) problem(`Choose one of: ${part?.enum?.join(', ')}.`, 'enum')
      return
    case 'yes-no':
      if (typeof value !== 'boolean') problem('Must be yes or no.', 'bool_type')
      return
    case 'settings':
      if (!isObject(value)) return void problem('Must be names with values.', 'dict_type')
      for (const [name, setting] of Object.entries(value)) {
        check(root, part?.additionalProperties as SchemaNode, setting, joinPath(path, name), true, problems)
      }
      return
    case 'named-settings': {
      if (!isObject(value)) return void problem('Must be names with values.', 'dict_type')
      const fields = fieldsOf(root, node)
      for (const [name, child] of fields) {
        check(root, child, value[name], joinPath(path, name), requires(root, node, name), problems)
      }
      const named = new Set(fields.map(([name]) => name))
      for (const [name, setting] of Object.entries(value)) {
        if (!named.has(name)) check(root, part?.additionalProperties as SchemaNode, setting, joinPath(path, name), true, problems)
      }
      return
    }
    case 'list': {
      if (!Array.isArray(value)) return void problem('Must be a list.', 'list_type')
      if (part?.minItems !== undefined && value.length < part.minItems) {
        problem(`Needs at least ${part.minItems}.`, 'too_short')
      } else if (part?.maxItems !== undefined && value.length > part.maxItems) {
        problem(`Can have at most ${part.maxItems}.`, 'too_long')
      }
      value.forEach((item, index) => check(root, part?.items, item, joinPath(path, index), true, problems))
      return
    }
    case 'group': {
      if (!isObject(value)) return void problem('Must be a group of fields.', 'model_type')
      const fields = fieldsOf(root, node)
      for (const [name, child] of fields) {
        check(root, child, value[name], joinPath(path, name), requires(root, node, name), problems)
      }
      if (part?.additionalProperties === false) {
        const known = new Set(fields.map(([name]) => name))
        for (const name of Object.keys(value).filter((key) => !known.has(key))) {
          problems.push({ path: joinPath(path, name), message: 'Not part of the scenario format.', type: 'extra_forbidden' })
        }
      }
      return
    }
  }
}

/** Whether a text matches a pattern from the format. A pattern JavaScript can't read is left to the backend. */
function matches(pattern: string, text: string): boolean {
  try {
    return new RegExp(pattern, 'u').test(text)
  } catch {
    return true
  }
}

/**
 * The test case IDs that more than one test case of a scenario (in the format's shape) uses, each with
 * the positions of the test cases that use it. The backend refuses such a scenario (a rule JSON Schema
 * can't express: run results and attacker events name a test case by its ID).
 */
export function repeatedTestCaseIds(scenario: unknown): Map<string, number[]> {
  const positions = new Map<string, number[]>()
  const testCases = isObject(scenario) && Array.isArray(scenario.test_cases) ? scenario.test_cases : []
  testCases.forEach((testCase, index) => {
    const id = isObject(testCase) ? testCase.test_case_id : undefined
    if (typeof id === 'string' && id !== '') positions.set(id, [...(positions.get(id) ?? []), index])
  })
  return new Map([...positions].filter(([, indexes]) => indexes.length > 1))
}

/**
 * Problems with the settings as the form edits them, which a request can't have: a setting needs a
 * name, two settings can't share one, and one the format names has its own field, so a row can't have
 * its name. Each is at the path of the setting's name (settingPath).
 */
export function settingProblems(root: ScenarioSchema, value: unknown, node: SchemaNode = root, path = ''): FieldError[] {
  const kind = kindOf(root, node)
  if (kind === 'group') {
    return fieldsOf(root, node).flatMap(([name, child]) =>
      settingProblems(root, isObject(value) ? value[name] : undefined, child, joinPath(path, name)),
    )
  }
  if (kind === 'list' && Array.isArray(value)) {
    const items = resolve(root, node)?.items
    return value.flatMap((item, index) => settingProblems(root, item, items, joinPath(path, index)))
  }
  if (kind === 'named-settings') {
    const settings = asNamedSettings(value)
    const fields = fieldsOf(root, node)
    return [
      ...fields.flatMap(([name, child]) => settingProblems(root, settings.named[name], child, joinPath(path, name))),
      ...rowProblems(settings.rows, path, new Set(fields.map(([name]) => name))),
    ]
  }
  if (kind !== 'settings' || !Array.isArray(value)) return []
  return rowProblems(value as SettingRow[], path, new Set())
}

/** The problems with each setting row's name: none, one another row has, or one that has its own field (named). */
function rowProblems(rows: SettingRow[], path: string, named: Set<string>): FieldError[] {
  const names = rows.map((row) => row.name.trim())
  return rows.flatMap((_, index): FieldError[] => {
    const name = names[index] ?? ''
    const at = settingPath(path, index, 'name')
    if (name === '') return [{ path: at, message: 'Fill in a name, or remove this setting.', type: 'setting_name_missing' }]
    if (named.has(name)) {
      return [{ path: at, message: 'This setting has its own field above. Use that instead.', type: 'setting_name_named' }]
    }
    if (names.indexOf(name) !== index) {
      return [{ path: at, message: 'Another setting has this name. Each needs its own.', type: 'setting_name_repeated' }]
    }
    return []
  })
}

/**
 * The field of the form that an error's path names, as the form names its fields: the path itself for
 * a group, list or field, and the setting's value (settingPath) for "environment_config.profile". A
 * path that goes past what the form draws stops at the last field it reaches. Null for a path that
 * names no field at all, such as "<root>", which the form shows above Save.
 *
 * value is what the operator has typed, which says which setting has a name and how many items a
 * list has.
 */
export function locate(root: ScenarioSchema, value: unknown, path: string): string | null {
  let node: SchemaNode | undefined = root
  let current = value
  let rest = path
  let field = ''
  while (rest !== '') {
    const kind = kindOf(root, node)
    if (kind === 'group') {
      const name = leadingField(fieldsOf(root, node), rest)
      if (name === undefined) break
      field = joinPath(field, name)
      node = resolve(root, node)?.properties?.[name]
      current = isObject(current) ? current[name] : undefined
      rest = rest.slice(name.length).replace(/^\./, '')
    } else if (kind === 'named-settings') {
      // A setting the format names is a field of its own; any other is a row, as for settings.
      const settings = asNamedSettings(current)
      const name = leadingField(fieldsOf(root, node), rest)
      if (name === undefined) {
        const index = settings.rows.findIndex((row) => row.name.trim() === rest)
        if (index !== -1) field = settingPath(field, index, 'value')
        break
      }
      field = joinPath(field, name)
      node = resolve(root, node)?.properties?.[name]
      current = settings.named[name]
      rest = rest.slice(name.length).replace(/^\./, '')
    } else if (kind === 'list') {
      const position = rest.match(/^\[(\d+)\]\.?/)
      const index = Number(position?.[1])
      if (!position || !Array.isArray(current) || index >= current.length) break
      field = joinPath(field, index)
      node = resolve(root, node)?.items
      current = current[index]
      rest = rest.slice(position[0].length)
    } else if (kind === 'settings') {
      const rows = Array.isArray(current) ? (current as SettingRow[]) : []
      const index = rows.findIndex((row) => row.name.trim() === rest)
      if (index !== -1) field = settingPath(field, index, 'value')
      break
    } else {
      break
    }
  }
  return field === '' ? null : field
}

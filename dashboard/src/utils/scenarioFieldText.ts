// Wording for the New scenario form's fields (task 5.5.2).
//
// The fields themselves come from the scenario format (see scenarioFormat.ts); this says how to word
// them: labels in the scenario page's words, help where the format's own description is written for
// developers, hints, and which texts get several lines. A field this doesn't list, such as one 2.6.1
// adds, gets its label from the format's title or its name, and its help from the format's
// description, so it still reads well.

import type { SchemaNode } from '@/api/types'

export interface FieldText {
  label: string
  /** Shown under the field; the format's description when there's no wording here. */
  help?: string
  /** Shown inside an empty field. */
  placeholder?: string
  /** Several lines of text, for longer writing. */
  multiline?: boolean
  /** For a list: what one item is called, e.g. "Test case" for "Test case 2". */
  itemLabel?: string
  /** For a list or settings: the add button's label. */
  addLabel?: string
}

/** Wording by field, with list positions written as [], e.g. "test_cases[].action". */
const FIELD_TEXT: Record<string, Partial<FieldText>> = {
  // The ID and the name are easy to mix up, so each one's help says what it's for, and how it differs.
  scenario_id: {
    label: 'Scenario ID',
    help:
      "The scenario's permanent code, for the system: its web address, its runs and commands use it. " +
      "Letters, numbers, dots, dashes and underscores, with no spaces. It can't be changed once the scenario is saved.",
    placeholder: 'e.g. scn-ssh-password-auth',
  },
  scenario_name: {
    label: 'Name',
    help:
      "The scenario's title, for people: it heads the scenario's page and shows in the Scenarios and Runs lists. " +
      'Plain words and spaces are fine. No two scenarios can share a name.',
    placeholder: 'e.g. SSH password authentication check',
  },
  description: { label: 'Description', multiline: true },
  target_template: {
    label: 'Target template',
    help: 'What the scenario runs against. Only the templates the range has are listed.',
  },
  vulnerability: { label: 'Vulnerability', help: 'What the scenario tests.' },
  'vulnerability.id': { label: 'ID', placeholder: 'e.g. OCMER-SSH-001' },
  'vulnerability.name': { label: 'Name' },
  'vulnerability.version': { label: 'Version', placeholder: 'e.g. 1.0' },
  environment_config: {
    label: 'Environment settings',
    help:
      'Names and values for the target. A run reads profile (baseline, default or lab) and replicas (how many ' +
      'targets, a whole number); other settings are saved with the scenario.',
    addLabel: 'Add setting',
  },
  // Used once the format names these two settings (2.6.1); until then they're rows like any other.
  'environment_config.profile': {
    label: 'Profile',
    help: 'Which configuration the target gets. A run uses baseline when none is chosen.',
  },
  'environment_config.replicas': {
    label: 'Replicas',
    help: "How many targets, a whole number from 1. A run uses 1 when it's empty.",
  },
  test_cases: {
    label: 'Test cases',
    help: 'Run in this order. Each needs its own ID.',
    itemLabel: 'Test case',
    addLabel: 'Add test case',
  },
  'test_cases[].test_case_id': {
    label: 'ID',
    help: 'Run results and attacker events refer to the test case by it.',
  },
  'test_cases[].action': { label: 'Action', multiline: true },
  'test_cases[].expected_outcome': { label: 'Expected outcome', multiline: true },
}

/** A field's path with list positions written as [], to look its wording up: "test_cases[].action". */
export function wordingPath(path: string): string {
  return path.replace(/\[\d+\]/g, '[]')
}

/** "expected_exit_code" becomes "Expected exit code". */
function labelFromName(name: string): string {
  const words = name.replace(/[_-]+/g, ' ').trim()
  return words.charAt(0).toUpperCase() + words.slice(1)
}

/**
 * How to word a field: its path (as the API's errors name it), its name in its group ('' for an item
 * of a list), and its part of the format, with any $ref followed.
 */
export function fieldText(path: string, name: string, part: SchemaNode | undefined): FieldText {
  const wording = FIELD_TEXT[wordingPath(path)] ?? {}
  const example = part?.examples?.[0]
  return {
    ...wording,
    label: wording.label ?? part?.title ?? labelFromName(name),
    help: wording.help ?? part?.description,
    placeholder: wording.placeholder ?? (typeof example === 'string' || typeof example === 'number' ? `e.g. ${example}` : undefined),
  }
}

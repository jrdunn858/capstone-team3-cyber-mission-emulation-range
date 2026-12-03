// Wording for the New scenario form's fields (task 5.5.2).
//
// The fields themselves come from the scenario format (see scenarioFormat.ts); this says how to word
// them: labels in the scenario page's words, help where the format's own description is written for
// developers, hints, and which texts get several lines. A field this doesn't list, such as one a
// later change to the format adds, gets its label from the format's title or its name, and its help
// from the format's description, so it still reads well.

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
  /**
   * For a choice: the words to show for a value that isn't plain words itself, such as "Command" for
   * CLI_COMMAND. The value is still what's saved, and a value this doesn't list shows as it is.
   */
  choiceLabels?: Record<string, string>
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
    help: 'The kind of machine the scenario tests. The list shows the kinds OCMER can start.',
  },
  // The format's own descriptions of the ID and the version are written for developers.
  vulnerability: { label: 'Vulnerability', help: 'What the scenario tests.' },
  'vulnerability.id': {
    label: 'ID',
    help: 'A reference number for the weakness, such as a CVE number or your own code.',
    placeholder: 'e.g. OCMER-SSH-001',
  },
  'vulnerability.name': { label: 'Name' },
  'vulnerability.version': {
    label: 'Version',
    help: 'The version of the weakness or tool being tested, such as 1.0.',
    placeholder: 'e.g. 1.0',
  },
  environment_config: {
    label: 'Environment settings',
    help:
      'Only Profile, Targets and Tool image change a run. Any other setting you add is kept with the scenario ' +
      'as a note.',
    addLabel: 'Add setting',
  },
  // The settings the format names: profile and replicas (2.6.1), each a dropdown of its allowed values,
  // and the tool image (2.6.2), any Docker image. Replicas is labelled Targets, as Run with… and the
  // comparison page call it; the scenario's and the run's pages list the setting by its own name.
  'environment_config.profile': {
    label: 'Profile',
    help:
      'How the target is set up. baseline and default are the same standard setup. lab is a second setup, so you ' +
      'can compare results between the two. A run uses baseline when none is chosen.',
  },
  'environment_config.replicas': {
    label: 'Targets',
    help:
      "How many copies of the target a run starts, 1 to 5. It starts 1 when none is chosen. The scenario's page " +
      'lists this setting as replicas.',
  },
  'environment_config.tool_image': {
    label: 'Tool image',
    help:
      "Any Docker image for the tool under test, such as alpine:3.20 or nicolaka/netshoot. A run starts it next to " +
      "the targets, on the run's private network with no internet, and removes it with them. Docker downloads it " +
      "if this computer doesn't have it. Leave it empty for no tool container.",
    placeholder: 'e.g. alpine:3.20',
  },
  test_cases: {
    label: 'Test cases',
    help: 'Run in this order. Each needs its own ID.',
    itemLabel: 'Test case',
    addLabel: 'Add test case',
  },
  'test_cases[].test_case_id': {
    label: 'ID',
    help: 'A short code such as tc-01, with no spaces. Results and the event log use it to say which test case they mean.',
  },
  'test_cases[].action': { label: 'Action', multiline: true },
  'test_cases[].expected_outcome': { label: 'Expected outcome', multiline: true },
  // A test case's steps (2.6.1): the exact commands a run carries out, and how to tell each passed.
  'test_cases[].steps': {
    label: 'Steps',
    help:
      'The commands that check this test case, run in order in the target or the tool container. It passes when ' +
      'every step passes. With no steps, a run records it as not run and ends as Failed.',
    itemLabel: 'Step',
    addLabel: 'Add step',
  },
  'test_cases[].steps[].action_type': {
    label: 'Kind',
    help: "The only kind of step so far: a command, as you'd type it in a terminal.",
    choiceLabels: { CLI_COMMAND: 'Command' },
  },
  'test_cases[].steps[].command': {
    label: 'Command',
    help: "As you'd type it in a Linux terminal. You can join commands with | or &&. The shell is sh, not bash.",
    placeholder: 'e.g. cat /etc/ocmer/config/target.conf',
    multiline: true,
  },
  'test_cases[].steps[].expected_exit_code': {
    label: 'Exit code',
    help:
      'The number the command must end with to pass, 0 to 255. Commands end with 0 when they succeed, so leave ' +
      '0 unless you expect the command to fail.',
  },
  'test_cases[].steps[].expected_output': {
    label: 'Output contains',
    help:
      "Text the command's output must contain, exactly as written (capital letters matter). Error messages only " +
      'count if the command ends with 2>&1.',
    placeholder: 'e.g. profile=lab',
  },
  'test_cases[].steps[].timeout_seconds': {
    label: 'Time limit (seconds)',
    help: '1 to 600. A run stops the command after 30 seconds when this is empty.',
  },
  'test_cases[].steps[].run_in': {
    label: 'Runs in',
    help:
      'Where the command runs. target, or none chosen: on a target, with full administrator rights (root). ' +
      'tool: in the tool container, which needs a Tool image in the settings above.',
  },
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

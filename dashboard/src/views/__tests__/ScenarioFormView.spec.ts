// Unit tests for the New scenario page's example list and template dropdown (5.5.2). The page is
// mounted with the real store and the API as a fake fetch (src/__tests__/fakeApi.ts).
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { enableAutoUnmount, flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import PrimeVue from 'primevue/config'
import Select from 'primevue/select'
import SelectButton from 'primevue/selectbutton'
import { createMemoryHistory, createRouter } from 'vue-router'

import { fakeApi, settle, type FakeApi } from '@/__tests__/fakeApi'
import type { ExampleScenario, Scenario, ScenarioSchema } from '@/api/types'
import { useScenarioFormStore } from '@/stores/scenarioForm'
import ScenarioFormView from '@/views/ScenarioFormView.vue'
import formatFile from '../../../../data/scenario.schema.json'
import minimalBaseline from '../../../../data/examples/valid/minimal-baseline.json'
import multiStepAudit from '../../../../data/examples/valid/multi-step-audit.json'
import aiCatalog from '../../../../data/ai/approved-templates.json'

const SERVED = structuredClone(formatFile) as ScenarioSchema
Object.assign(SERVED.properties!.target_template!, { enum: ['linux-basic'], default: 'linux-basic' })

const EXAMPLES: ExampleScenario[] = [
  { example_id: 'minimal-baseline', source: 'example_file', scenario: minimalBaseline as Scenario },
  { example_id: 'multi-step-audit', source: 'example_file', scenario: multiStepAudit as Scenario },
  {
    example_id: 'linux-basic-os-check',
    source: 'ai_template',
    scenario: aiCatalog.templates[0]!.scenario as Scenario,
    supported_goals: aiCatalog.templates[0]!.supported_goals,
  },
]

/** POST /api/scenarios/drafts's answer: the template's scenario, saved under -2 since its ID was taken. */
const DRAFT = {
  scenario_id: 'scn-linux-basic-os-check-2',
  scenario_name: 'Linux target operating system check (2)',
  approval_status: 'pending_approval',
  mode: 'template',
  template_id: 'linux-basic-os-check',
  model: 'llama3.2:3b',
}

/** POST /api/scenarios/drafts's answer for a draft the AI wrote (3.7). */
const WRITTEN = {
  scenario_id: 'scn-lab-hostname-check',
  scenario_name: 'Lab hostname check',
  approval_status: 'pending_approval',
  mode: 'write',
  template_id: null,
  model: 'llama3.2:3b',
}

enableAutoUnmount(afterEach)

let api: FakeApi
let pinia: Pinia

beforeEach(() => {
  pinia = createPinia()
  setActivePinia(pinia)
  api = fakeApi()
})

afterEach(() => {
  expect(api.unanswered).toEqual([])
})

/** The New scenario page, loaded, with the examples answering with `examples`. */
async function page(examples: ExampleScenario[] | 'fail' = EXAMPLES) {
  api.reply('GET', '/api/scenarios/schema', { status: 200, json: SERVED })
  api.reply('GET', '/api/scenarios', { status: 200, json: [] })
  api.reply(
    'GET',
    '/api/scenarios/examples',
    examples === 'fail' ? { status: 500, json: { detail: 'Internal Server Error' } } : { status: 200, json: examples },
  )
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/scenarios/new', name: 'scenario-new', component: ScenarioFormView },
      { path: '/scenarios/:scenarioId', name: 'scenario-detail', component: { template: '<p>Saved</p>' } },
      { path: '/scenarios/:scenarioId/review', name: 'scenario-review', component: { template: '<p>Review</p>' } },
    ],
  })
  await router.push('/scenarios/new')
  const wrapper = mount(ScenarioFormView, {
    global: { plugins: [pinia, router, [PrimeVue, { theme: 'none' }]], stubs: { teleport: true } },
    attachTo: document.body,
  })
  await settle()
  await flushPromises()
  return { wrapper, store: useScenarioFormStore(), router }
}

/** The dropdown whose input has this id: the example list is "start-from", a field "field-<path>". */
function dropdown(wrapper: VueWrapper, inputId: string) {
  const found = wrapper.findAllComponents(Select).find((select) => select.props('inputId') === inputId)
  if (!found) throw new Error(`No dropdown with input ${inputId}`)
  return found
}

/**
 * Pick an example from the list, as choosing it with the mouse or keyboard does: the list says what was
 * chosen, puts the focus back on itself as it closes, and then says it has closed.
 */
async function pick(wrapper: VueWrapper, key: string) {
  const list = dropdown(wrapper, 'start-from')
  list.vm.$emit('update:modelValue', key)
  await flushPromises()
  list.find('input, [role="combobox"]').element.dispatchEvent(new FocusEvent('focus'))
  ;(list.find('[role="combobox"]').element as HTMLElement).focus()
  list.vm.$emit('hide')
  await flushPromises()
}

const button = (wrapper: VueWrapper, label: string) => wrapper.findAll('button').find((found) => found.text() === label)

/** A field's choices when each is shown as its own value. */
const shownAsIs = (values: string[]) => values.map((value) => ({ value, label: value }))

describe('Draft with AI', () => {
  const GOAL = aiCatalog.templates[0]!.supported_goals[1]!

  /** Choose a goal in Draft with AI's list. */
  async function choose(wrapper: VueWrapper, goal: string) {
    dropdown(wrapper, 'draft-goal').vm.$emit('update:modelValue', goal)
    await flushPromises()
  }

  it("lists the AI planner's goals under each template's name, and drafts only once one is chosen", async () => {
    const { wrapper } = await page()

    expect(dropdown(wrapper, 'draft-goal').props('options')).toEqual([
      {
        label: aiCatalog.templates[0]!.scenario.scenario_name,
        items: aiCatalog.templates[0]!.supported_goals.map((goal) => ({ label: goal, value: goal })),
      },
    ])
    expect(button(wrapper, 'Draft with AI')!.attributes('disabled')).toBeDefined()
    await choose(wrapper, GOAL)
    expect(button(wrapper, 'Draft with AI')!.attributes('disabled')).toBeUndefined()
  })

  it("shows each template's name in the open list as a heading marked Template, so it isn't taken for a goal", async () => {
    const { wrapper } = await page()

    await dropdown(wrapper, 'draft-goal').find('[role="combobox"]').trigger('click')
    await flushPromises()

    const open = wrapper.get('.p-select-overlay')
    const headings = open.findAll('.p-select-option-group')
    expect(headings.map((heading) => heading.text())).toEqual([
      `Template: ${aiCatalog.templates[0]!.scenario.scenario_name}`,
    ])
    expect(headings[0]!.get('.pi-clone').attributes('aria-hidden')).toBe('true')
    // The goals under it are the ones that can be picked, as before.
    expect(open.findAll('.p-select-option').map((goal) => goal.text())).toEqual(aiCatalog.templates[0]!.supported_goals)
  })

  it("drafts for the chosen goal and opens the draft's review page, with the form left as it was", async () => {
    const { wrapper, store, router } = await page()
    store.draft!.description = 'My own words'
    api.reply('POST', '/api/scenarios/drafts', { status: 201, json: DRAFT })
    await choose(wrapper, GOAL)

    await button(wrapper, 'Draft with AI')!.trigger('click')
    await flushPromises()

    expect(api.calls.filter((call) => call.method === 'POST')).toEqual([
      { method: 'POST', path: '/api/scenarios/drafts', body: { goal: GOAL, mode: 'template' } },
    ])
    expect(router.currentRoute.value.fullPath).toBe(`/scenarios/${DRAFT.scenario_id}/review`)
    expect(store.draft?.description).toBe('My own words')
  })

  describe('written by the AI (3.7)', () => {
    /** Choose "Written by the AI" above the goal. */
    async function writeMode(wrapper: VueWrapper) {
      wrapper.findComponent(SelectButton).vm.$emit('update:modelValue', 'write')
      await flushPromises()
    }

    it('offers a text box in place of the list, and drafts only once something is typed', async () => {
      const { wrapper } = await page()

      await writeMode(wrapper)

      expect(wrapper.find('#draft-goal').exists()).toBe(false)
      const box = wrapper.find('textarea#draft-own-goal')
      expect(box.attributes('maxlength')).toBe('1000')
      expect(button(wrapper, 'Draft with AI')!.attributes('disabled')).toBeDefined()
      await box.setValue('   ')
      expect(button(wrapper, 'Draft with AI')!.attributes('disabled')).toBeDefined()
      await box.setValue('Check the lab hostname')
      expect(button(wrapper, 'Draft with AI')!.attributes('disabled')).toBeUndefined()
      expect(wrapper.find('#draft-own-goal-count').text()).toBe('22 of 1,000 characters')
    })

    it("sends the typed goal for the AI to write, and opens the draft's review page", async () => {
      const { wrapper, router } = await page()
      api.reply('POST', '/api/scenarios/drafts', { status: 201, json: WRITTEN })
      await writeMode(wrapper)
      await wrapper.find('textarea#draft-own-goal').setValue('  Check the lab hostname \n')

      await button(wrapper, 'Draft with AI')!.trigger('click')
      await flushPromises()

      expect(api.calls.filter((call) => call.method === 'POST')).toEqual([
        { method: 'POST', path: '/api/scenarios/drafts', body: { goal: 'Check the lab hostname', mode: 'write' } },
      ])
      expect(router.currentRoute.value.fullPath).toBe(`/scenarios/${WRITTEN.scenario_id}/review`)
    })

    it("says why the AI wouldn't write one, and keeps what was typed", async () => {
      const { wrapper, router } = await page()
      const reason = "The AI says this target can't check the goal: The target has no SSH server."
      api.reply('POST', '/api/scenarios/drafts', { status: 422, json: { detail: reason } })
      await writeMode(wrapper)
      await wrapper.find('textarea#draft-own-goal').setValue('Check that SSH password authentication is off')

      await button(wrapper, 'Draft with AI')!.trigger('click')
      await flushPromises()

      expect(wrapper.find('.draft-error').text()).toBe(`No draft was saved. ${reason}`)
      expect(wrapper.find('.draft-error details').exists()).toBe(false)
      expect((wrapper.find('textarea#draft-own-goal').element as HTMLTextAreaElement).value).toBe(
        'Check that SSH password authentication is off',
      )
      expect(router.currentRoute.value.fullPath).toBe('/scenarios/new')
    })
  })

  it('says it is drafting, with Save and both lists off, until the AI answers', async () => {
    const { wrapper, store } = await page()
    // A form ready to save, so Save is on until drafting starts.
    store.startFrom(EXAMPLES[0]!)
    Object.assign(store.draft!, { scenario_id: 'scn-mine', scenario_name: 'Mine' })
    await flushPromises()
    expect(button(wrapper, 'Save scenario')!.attributes('disabled')).toBeUndefined()
    const release = api.hold('POST', '/api/scenarios/drafts', { status: 201, json: DRAFT })
    await choose(wrapper, GOAL)

    await button(wrapper, 'Draft with AI')!.trigger('click')
    await flushPromises()

    expect(wrapper.find('[role="status"]').text()).toBe('Drafting… this can take a minute or two.')
    expect(button(wrapper, 'Save scenario')!.attributes('disabled')).toBeDefined()
    expect(dropdown(wrapper, 'draft-goal').props('disabled')).toBe(true)
    expect(dropdown(wrapper, 'start-from').props('disabled')).toBe(true)
    await release()
    await flushPromises()
    expect(wrapper.find('[role="status"]').text()).toBe('')
  })

  it('says why no draft was saved, and stays on the page so it can be tried again', async () => {
    const { wrapper, router } = await page()
    api.reply('POST', '/api/scenarios/drafts', {
      status: 502,
      json: { detail: 'Ollama returned an invalid scenario response structure.' },
    })
    await choose(wrapper, GOAL)

    await button(wrapper, 'Draft with AI')!.trigger('click')
    await flushPromises()

    // In plain words, with the API's own kept closed under Technical details.
    const error = wrapper.find('.draft-error')
    expect(error.text()).toContain(
      "No draft was saved: the AI's answer couldn't be used. Select Draft with AI again; a second try usually works.",
    )
    const details = error.find('details')
    expect(details.attributes('open')).toBeUndefined()
    expect(details.find('summary').text()).toBe('Technical details')
    expect(details.text()).toContain('Ollama returned an invalid scenario response structure.')
    expect(router.currentRoute.value.name).toBe('scenario-new')
    expect(button(wrapper, 'Draft with AI')!.attributes('disabled')).toBeUndefined()
  })

  it("says there are no goals to draft for when the examples couldn't be loaded", async () => {
    const { wrapper } = await page('fail')

    expect(dropdown(wrapper, 'draft-goal').props('disabled')).toBe(true)
    expect(wrapper.text()).toContain("No goals to draft for: the AI planner's templates couldn't be loaded.")
  })
})

describe('the target template', () => {
  it('is a dropdown of the listed templates, with the only one chosen', async () => {
    const { wrapper } = await page()

    const template = dropdown(wrapper, 'field-target_template')
    expect(template.props('options')).toEqual(shownAsIs(['linux-basic']))
    expect(template.props('modelValue')).toBe('linux-basic')
  })
})

describe('Start from an example', () => {
  it('lists the examples by name, the example files apart from the AI planner templates', async () => {
    const { wrapper } = await page()

    // The API lists minimal-baseline first. It has no steps, so a run of it as it is ends as Failed:
    // the list puts it after the example that can be run, and says why.
    expect(dropdown(wrapper, 'start-from').props('options')).toEqual([
      {
        label: 'Examples',
        items: [
          { key: 'example_file:multi-step-audit', label: multiStepAudit.scenario_name },
          { key: 'example_file:minimal-baseline', label: `${minimalBaseline.scenario_name} (no steps)` },
        ],
      },
      {
        label: 'AI planner templates',
        items: [{ key: 'ai_template:linux-basic-os-check', label: aiCatalog.templates[0]!.scenario.scenario_name }],
      },
    ])
  })

  it('lists an example with steps on only some test cases after the complete ones, and says so', async () => {
    const partly = structuredClone(multiStepAudit) as Scenario
    delete partly.test_cases[1]!.steps
    const { wrapper } = await page([
      { example_id: 'partly', source: 'example_file', scenario: { ...partly, scenario_name: 'Partly checked' } },
      EXAMPLES[1]!,
    ])

    expect(dropdown(wrapper, 'start-from').props('options')).toEqual([
      {
        label: 'Examples',
        items: [
          { key: 'example_file:multi-step-audit', label: multiStepAudit.scenario_name },
          { key: 'example_file:partly', label: 'Partly checked (some test cases have no steps)' },
        ],
      },
    ])
  })

  it('fills an untouched form at once, and goes to the ID, which is left to fill in', async () => {
    const { wrapper, store } = await page()

    await pick(wrapper, 'example_file:multi-step-audit')

    expect(store.startedFrom).toEqual(EXAMPLES[1])
    expect(store.draft?.vulnerability).toEqual(multiStepAudit.vulnerability)
    expect(store.draft?.scenario_id).toBe('')
    expect(wrapper.text()).not.toContain("Replace what you've typed")
    expect(document.activeElement?.id).toBe('field-scenario_id')
    expect(dropdown(wrapper, 'start-from').props('modelValue')).toBe('example_file:multi-step-audit')
  })

  it('asks before replacing what has been typed, and keeps it when told to', async () => {
    const { wrapper, store } = await page()
    store.draft!.description = 'My own words'
    await flushPromises()

    await pick(wrapper, 'example_file:minimal-baseline')

    expect(wrapper.text()).toContain(`Replace what you've typed with “${minimalBaseline.scenario_name}”?`)
    expect(store.draft?.description).toBe('My own words')
    await button(wrapper, 'Keep what I typed')!.trigger('click')
    expect(wrapper.text()).not.toContain("Replace what you've typed")
    expect(store.draft?.description).toBe('My own words')
    expect(dropdown(wrapper, 'start-from').props('modelValue')).toBeNull()
  })

  it('replaces what has been typed when told to', async () => {
    const { wrapper, store } = await page()
    store.draft!.description = 'My own words'
    await flushPromises()
    await pick(wrapper, 'ai_template:linux-basic-os-check')

    await button(wrapper, 'Replace')!.trigger('click')
    await flushPromises()

    expect(store.draft?.description).toBe(aiCatalog.templates[0]!.scenario.description)
    expect(store.startedFrom).toEqual(EXAMPLES[2])
    expect(wrapper.text()).not.toContain("Replace what you've typed")
    expect(document.activeElement?.id).toBe('field-scenario_id')
  })

  it("doesn't take the focus when the list closes without filling the form", async () => {
    const { wrapper } = await page()
    const list = dropdown(wrapper, 'start-from')
    ;(list.find('[role="combobox"]').element as HTMLElement).focus()

    list.vm.$emit('hide')
    await flushPromises()

    expect(document.activeElement?.id).toBe('start-from')
  })

  it('is turned off, with the reason, when the examples could not be loaded, and the form still works', async () => {
    const { wrapper } = await page('fail')

    expect(dropdown(wrapper, 'start-from').props('disabled')).toBe(true)
    expect(wrapper.text()).toContain("The examples couldn't be loaded. Internal Server Error")
    expect(dropdown(wrapper, 'field-target_template').props('modelValue')).toBe('linux-basic')
  })
})

describe('steps and run settings (2.6.1)', () => {
  it("draws an example's steps as fields, and its profile in a dropdown of the format's profiles", async () => {
    const { wrapper } = await page()

    await pick(wrapper, 'example_file:multi-step-audit')

    const command = wrapper.find<HTMLTextAreaElement>('#field-test_cases-0-steps-0-command')
    expect(command.element.value).toBe(multiStepAudit.test_cases[0]!.steps![0]!.command)
    expect(wrapper.find<HTMLInputElement>('#field-test_cases-3-steps-0-expected_output').element.value).toBe('profile=lab')
    expect(dropdown(wrapper, 'field-environment_config-profile').props('modelValue')).toBe('lab')
    expect(dropdown(wrapper, 'field-environment_config-profile').props('options')).toEqual(
      shownAsIs(['baseline', 'default', 'lab']),
    )
    expect(dropdown(wrapper, 'field-environment_config-replicas').props('options')).toEqual(
      shownAsIs(['1', '2', '3', '4', '5']),
    )
    expect(wrapper.text()).not.toContain('Coming with 2.6.1')
  })

  it("shows a step's kind in plain words, and still saves the format's own value", async () => {
    const { wrapper, store } = await page()

    await pick(wrapper, 'example_file:multi-step-audit')

    const kind = dropdown(wrapper, 'field-test_cases-0-steps-0-action_type')
    expect(kind.props('options')).toEqual([{ value: 'CLI_COMMAND', label: 'Command' }])
    expect(kind.props('modelValue')).toBe('CLI_COMMAND')
    expect(kind.text()).toBe('Command')
    const testCases = store.draft?.test_cases as { steps: { action_type: string }[] }[]
    expect(testCases[0]!.steps[0]!.action_type).toBe('CLI_COMMAND')
  })

  it('calls the number of targets Targets, as Run with… does, and says which setting that is', async () => {
    const { wrapper } = await page()

    const label = wrapper.find('label[for="field-environment_config-replicas"]')
    expect(label.text()).toBe('Targets (optional)')
    expect(wrapper.find('#field-environment_config-replicas-help').text()).toContain('lists this setting as replicas')
  })

  it("shows the API's problem with a whole step on that step", async () => {
    const { wrapper, store } = await page()
    await pick(wrapper, 'example_file:multi-step-audit')
    store.draft!.scenario_id = 'scn-audit-copy'
    store.draft!.scenario_name = 'Audit copy'
    await flushPromises()
    const problem = { path: 'test_cases[0].steps[0]', message: 'This step is refused.', type: 'value_error' }
    api.reply('POST', '/api/scenarios', {
      status: 422,
      json: { detail: `Scenario validation failed (1 error(s)): ${problem.path}: ${problem.message}`, errors: [problem] },
    })

    await button(wrapper, 'Save scenario')!.trigger('click')
    await settle()
    await flushPromises()

    const shown = wrapper.find('#field-test_cases-0-steps-0')
    expect(shown.exists()).toBe(true)
    expect(shown.text()).toBe('This step is refused.')
  })
})

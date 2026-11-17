// Unit tests for the New scenario page's example list and template dropdown (5.5.2). The page is
// mounted with the real store and the API as a fake fetch (src/__tests__/fakeApi.ts).
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { enableAutoUnmount, flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import PrimeVue from 'primevue/config'
import Select from 'primevue/select'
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
  { example_id: 'linux-basic-os-check', source: 'ai_template', scenario: aiCatalog.templates[0]!.scenario as Scenario },
]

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
    ],
  })
  await router.push('/scenarios/new')
  const wrapper = mount(ScenarioFormView, {
    global: { plugins: [pinia, router, [PrimeVue, { theme: 'none' }]], stubs: { teleport: true } },
    attachTo: document.body,
  })
  await settle()
  await flushPromises()
  return { wrapper, store: useScenarioFormStore() }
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

describe('the target template', () => {
  it('is a dropdown of the listed templates, with the only one chosen', async () => {
    const { wrapper } = await page()

    const template = dropdown(wrapper, 'field-target_template')
    expect(template.props('options')).toEqual(['linux-basic'])
    expect(template.props('modelValue')).toBe('linux-basic')
  })
})

describe('Start from an example', () => {
  it('lists the examples by name, the example files apart from the AI planner templates', async () => {
    const { wrapper } = await page()

    expect(dropdown(wrapper, 'start-from').props('options')).toEqual([
      {
        label: 'Examples',
        items: [
          { key: 'example_file:minimal-baseline', label: minimalBaseline.scenario_name },
          { key: 'example_file:multi-step-audit', label: multiStepAudit.scenario_name },
        ],
      },
      {
        label: 'AI planner templates',
        items: [{ key: 'ai_template:linux-basic-os-check', label: aiCatalog.templates[0]!.scenario.scenario_name }],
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

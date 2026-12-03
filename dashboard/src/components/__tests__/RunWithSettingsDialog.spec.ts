// Unit tests for Run with… (5.8.3, 5.8.4): choosing one or several settings to run a scenario with,
// on the target templates the scenario format lists (1.8.1).
import { afterEach, describe, expect, it } from 'vitest'
import { enableAutoUnmount, flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import PrimeVue from 'primevue/config'
import InputNumber from 'primevue/inputnumber'
import Select from 'primevue/select'

import RunWithSettingsDialog from '@/components/RunWithSettingsDialog.vue'
import type { ChosenSettings } from '@/utils/runSettings'

enableAutoUnmount(afterEach)

const BASIC = 'linux-basic'
const SSH = 'linux-ssh'
const TEMPLATES = [BASIC, SSH]
/** The scenario's own settings. */
const OWN: ChosenSettings = { target_template: BASIC, profile: 'lab', replicas: 2 }

interface Props {
  own: ChosenSettings
  templates: string[] | null
  templatesError: string | null
  busy: boolean
  error: string | null
}

/** The dialog, open. Its content shows a tick after it's mounted, once its portal is. */
async function open(props: Partial<Props> = {}) {
  const wrapper = mount(RunWithSettingsDialog, {
    props: { visible: true, own: OWN, templates: TEMPLATES, templatesError: null, busy: false, error: null, ...props },
    global: { plugins: [[PrimeVue, { theme: 'none' }]], stubs: { teleport: true } },
    attachTo: document.body,
  })
  await flushPromises()
  return wrapper
}

const button = (wrapper: VueWrapper, label: string) =>
  wrapper.findAll('button').find((found) => found.text() === label || found.attributes('aria-label') === label)

/** Each row's choice of target template, or of profile, in order. */
const selects = (wrapper: VueWrapper, kind: 'template' | 'profile') =>
  wrapper.findAllComponents(Select).filter((select) => String(select.props('inputId')).startsWith(`run-with-${kind}-`))

/** The settings each row shows now. */
function rows(wrapper: VueWrapper): ChosenSettings[] {
  const templates = selects(wrapper, 'template').map((select) => select.props('modelValue'))
  const profiles = selects(wrapper, 'profile').map((select) => select.props('modelValue'))
  const replicas = wrapper.findAllComponents(InputNumber).map((input) => input.props('modelValue'))
  return templates.map((template, index) => ({
    target_template: template,
    profile: profiles[index],
    replicas: replicas[index] as number,
  }))
}

async function choose(wrapper: VueWrapper, row: number, settings: Partial<ChosenSettings>) {
  if (settings.target_template) selects(wrapper, 'template')[row]!.vm.$emit('update:modelValue', settings.target_template)
  if (settings.profile) selects(wrapper, 'profile')[row]!.vm.$emit('update:modelValue', settings.profile)
  if (settings.replicas) wrapper.findAllComponents(InputNumber)[row]!.vm.$emit('update:modelValue', settings.replicas)
  await flushPromises()
}

describe('RunWithSettingsDialog', () => {
  it("starts from the scenario's own settings, ready to run once", async () => {
    const wrapper = await open()

    expect(rows(wrapper)).toEqual([OWN])
    expect(button(wrapper, 'Run')?.attributes('disabled')).toBeUndefined()
    expect(button(wrapper, 'Remove settings 1')).toBeUndefined()
  })

  it('offers the target templates the scenario format lists, under a label', async () => {
    const wrapper = await open()

    const [template] = selects(wrapper, 'template')
    expect(template!.props('options')).toEqual(TEMPLATES)
    expect(wrapper.find('label[for="run-with-template-0"]').text()).toBe('Target template')
  })

  it("offers the scenario's own template even when it isn't listed, and only it until the list loads", async () => {
    const unlisted = await open({ own: { ...OWN, target_template: 'linux-hardened' } })
    expect(selects(unlisted, 'template')[0]!.props('options')).toEqual([...TEMPLATES, 'linux-hardened'])
    unlisted.unmount()

    const loading = await open({ templates: null })
    expect(selects(loading, 'template')[0]!.props('options')).toEqual([BASIC])
    await loading.setProps({ templates: TEMPLATES })
    expect(selects(loading, 'template')[0]!.props('options')).toEqual(TEMPLATES)
  })

  it('runs with the settings chosen, on another target template', async () => {
    const wrapper = await open()
    await choose(wrapper, 0, { target_template: SSH, profile: 'baseline', replicas: 3 })

    await button(wrapper, 'Run')!.trigger('click')

    expect(wrapper.emitted('run')).toEqual([[[{ target_template: SSH, profile: 'baseline', replicas: 3 }]]])
  })

  it('adds the settings to compare with, and runs each to compare them', async () => {
    const wrapper = await open()

    await button(wrapper, 'Add settings')!.trigger('click')

    expect(rows(wrapper)).toEqual([OWN, { target_template: BASIC, profile: 'baseline', replicas: 2 }])
    await button(wrapper, 'Run each and compare')!.trigger('click')
    expect(wrapper.emitted('run')).toEqual([[[OWN, { target_template: BASIC, profile: 'baseline', replicas: 2 }]]])
  })

  it('adds the next target template once both profiles are taken, to compare the scenario on each', async () => {
    const wrapper = await open()

    await button(wrapper, 'Add settings')!.trigger('click')
    await button(wrapper, 'Add settings')!.trigger('click')

    expect(rows(wrapper)[2]).toEqual({ target_template: SSH, profile: 'baseline', replicas: 2 })
  })

  it("won't run two settings that give the same environment, and says which, until one is on another template", async () => {
    const wrapper = await open()
    await button(wrapper, 'Add settings')!.trigger('click')

    await choose(wrapper, 1, { profile: 'lab' })

    expect(wrapper.text()).toContain('Settings 1 and 2 give the same environment.')
    const run = button(wrapper, 'Run each and compare')!
    expect(run.attributes('disabled')).toBeDefined()
    await run.trigger('click')
    expect(wrapper.emitted('run')).toBeUndefined()

    await choose(wrapper, 1, { target_template: SSH })

    expect(wrapper.text()).not.toContain('give the same environment')
    await button(wrapper, 'Run each and compare')!.trigger('click')
    expect(wrapper.emitted('run')).toEqual([[[OWN, { ...OWN, target_template: SSH }]]])
  })

  it('removes settings, and adds no more than four', async () => {
    const wrapper = await open()
    for (let added = 0; added < 3; added += 1) await button(wrapper, 'Add settings')!.trigger('click')

    expect(rows(wrapper)).toHaveLength(4)
    expect(button(wrapper, 'Add settings')!.attributes('disabled')).toBeDefined()
    await button(wrapper, 'Remove settings 2')!.trigger('click')
    expect(rows(wrapper)).toHaveLength(3)
    expect(button(wrapper, 'Add settings')!.attributes('disabled')).toBeUndefined()
  })

  it("starts again from the scenario's own settings each time it opens", async () => {
    const wrapper = await open()
    await button(wrapper, 'Add settings')!.trigger('click')
    await choose(wrapper, 0, { target_template: SSH })

    await wrapper.setProps({ visible: false })
    await wrapper.setProps({ visible: true })

    expect(rows(wrapper)).toEqual([OWN])
  })

  it("says why only the scenario's own target template can be chosen when the others couldn't be loaded", async () => {
    const reason = "The scenario format on the server can't be read"
    const wrapper = await open({ templates: null, templatesError: reason })

    expect(wrapper.text()).toContain(
      `Only the scenario's own target template can be chosen: the others couldn't be loaded. ${reason}`,
    )
    expect(selects(wrapper, 'template')[0]!.props('options')).toEqual([BASIC])
    // A list loaded before is still offered, so a later failure isn't shown.
    await wrapper.setProps({ templates: TEMPLATES })
    expect(wrapper.text()).not.toContain("couldn't be loaded")
  })

  it("shows why the last start failed, and can't be used while starting", async () => {
    const wrapper = await open({ busy: true, error: 'Scenario scn-a is rejected; only approved scenarios can be run' })

    expect(wrapper.text()).toContain("The run wasn't started. Scenario scn-a is rejected; only approved scenarios can be run")
    expect(button(wrapper, 'Add settings')!.attributes('disabled')).toBeDefined()
    expect(button(wrapper, 'Cancel')!.attributes('disabled')).toBeDefined()
    for (const select of wrapper.findAllComponents(Select)) expect(select.props('disabled')).toBe(true)
  })
})

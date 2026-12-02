// Unit tests for Run with… (5.8.3, 5.8.4): choosing one or several settings to run a scenario with.
import { afterEach, describe, expect, it } from 'vitest'
import { enableAutoUnmount, flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import PrimeVue from 'primevue/config'
import InputNumber from 'primevue/inputnumber'
import Select from 'primevue/select'

import RunWithSettingsDialog from '@/components/RunWithSettingsDialog.vue'
import type { ChosenSettings } from '@/utils/runSettings'

enableAutoUnmount(afterEach)

/** The dialog, open. Its content shows a tick after it's mounted, once its portal is. */
async function open(props: Partial<{ own: ChosenSettings; busy: boolean; error: string | null }> = {}) {
  const wrapper = mount(RunWithSettingsDialog, {
    props: { visible: true, own: { profile: 'lab', replicas: 2 }, busy: false, error: null, ...props },
    global: { plugins: [[PrimeVue, { theme: 'none' }]], stubs: { teleport: true } },
    attachTo: document.body,
  })
  await flushPromises()
  return wrapper
}

const button = (wrapper: VueWrapper, label: string) =>
  wrapper.findAll('button').find((found) => found.text() === label || found.attributes('aria-label') === label)

/** The settings each row shows now. */
function rows(wrapper: VueWrapper): ChosenSettings[] {
  const profiles = wrapper.findAllComponents(Select).map((select) => select.props('modelValue'))
  const replicas = wrapper.findAllComponents(InputNumber).map((input) => input.props('modelValue'))
  return profiles.map((profile, index) => ({ profile, replicas: replicas[index] as number }))
}

async function choose(wrapper: VueWrapper, row: number, settings: Partial<ChosenSettings>) {
  if (settings.profile) wrapper.findAllComponents(Select)[row]!.vm.$emit('update:modelValue', settings.profile)
  if (settings.replicas) wrapper.findAllComponents(InputNumber)[row]!.vm.$emit('update:modelValue', settings.replicas)
  await flushPromises()
}

describe('RunWithSettingsDialog', () => {
  it("starts from the scenario's own settings, ready to run once", async () => {
    const wrapper = await open()

    expect(rows(wrapper)).toEqual([{ profile: 'lab', replicas: 2 }])
    expect(button(wrapper, 'Run')?.attributes('disabled')).toBeUndefined()
    expect(button(wrapper, 'Remove settings 1')).toBeUndefined()
  })

  it('runs with the settings chosen', async () => {
    const wrapper = await open()
    await choose(wrapper, 0, { profile: 'baseline', replicas: 3 })

    await button(wrapper, 'Run')!.trigger('click')

    expect(wrapper.emitted('run')).toEqual([[[{ profile: 'baseline', replicas: 3 }]]])
  })

  it('adds the settings to compare with, and runs each to compare them', async () => {
    const wrapper = await open()

    await button(wrapper, 'Add settings')!.trigger('click')

    expect(rows(wrapper)).toEqual([
      { profile: 'lab', replicas: 2 },
      { profile: 'baseline', replicas: 2 },
    ])
    await button(wrapper, 'Run each and compare')!.trigger('click')
    expect(wrapper.emitted('run')).toEqual([
      [
        [
          { profile: 'lab', replicas: 2 },
          { profile: 'baseline', replicas: 2 },
        ],
      ],
    ])
  })

  it("won't run two settings that give the same environment, and says which", async () => {
    const wrapper = await open()
    await button(wrapper, 'Add settings')!.trigger('click')

    await choose(wrapper, 1, { profile: 'lab' })

    expect(wrapper.text()).toContain('Settings 1 and 2 give the same environment.')
    const run = button(wrapper, 'Run each and compare')!
    expect(run.attributes('disabled')).toBeDefined()
    await run.trigger('click')
    expect(wrapper.emitted('run')).toBeUndefined()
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

  it('starts again from the scenario\'s own settings each time it opens', async () => {
    const wrapper = await open()
    await button(wrapper, 'Add settings')!.trigger('click')

    await wrapper.setProps({ visible: false })
    await wrapper.setProps({ visible: true })

    expect(rows(wrapper)).toEqual([{ profile: 'lab', replicas: 2 }])
  })

  it("shows why the last start failed, and can't be used while starting", async () => {
    const wrapper = await open({ busy: true, error: 'Scenario scn-a is rejected; only approved scenarios can be run' })

    expect(wrapper.text()).toContain("The run wasn't started. Scenario scn-a is rejected; only approved scenarios can be run")
    expect(button(wrapper, 'Add settings')!.attributes('disabled')).toBeDefined()
    expect(button(wrapper, 'Cancel')!.attributes('disabled')).toBeDefined()
  })
})

// Unit tests for KillSwitchButton (5.4.2, with the error answers from 5.4.3), task 5.6.1. The button
// is mounted in a host that passes it the run detail store's run, as the run detail page does, so a
// reload after a kill shows as it would on the page. The API is a fake fetch (src/__tests__/fakeApi.ts).
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import PrimeVue from 'primevue/config'
import { defineComponent, h } from 'vue'

import { fakeApi, settle, type FakeApi } from '@/__tests__/fakeApi'
import type { RunDetail, RunStatus } from '@/api/types'
import KillSwitchButton from '@/components/KillSwitchButton.vue'
import run0005 from '@/mocks/fixtures/runs/run-0005.json'
import { useRunDetailStore } from '@/stores/runDetail'

const RUNNING = run0005 as RunDetail
const KILLED: RunDetail = {
  ...RUNNING,
  status: 'killed',
  killed_by: 'dana',
  killed_at: '2026-10-05T15:10:00Z',
  kill_reason: 'Wrong target',
}
const KILL = ['POST', '/api/runs/run-0005/kill'] as const
const ACCEPTED = {
  status: 202,
  json: { run_id: 'run-0005', status: 'killed', killed_by: 'dana', killed_at: '2026-10-05T15:10:00Z', kill_reason: 'Wrong target' },
}
const NO_BACKEND = 'Could not reach the API server. Check that the backend is running (./run-backend.ps1 starts it).'

enableAutoUnmount(afterEach)

let api: FakeApi
let pinia: Pinia

beforeEach(() => {
  pinia = createPinia()
  setActivePinia(pinia)
  api = fakeApi()
  localStorage.clear()
})

afterEach(() => {
  expect(api.unanswered).toEqual([])
})

/** The run detail page's part: shows the kill switch for the store's run, whatever it reloads as. */
const Page = defineComponent(() => {
  const store = useRunDetailStore()
  return () => (store.run ? h(KillSwitchButton, { run: store.run }) : null)
})

/** The kill switch for a run the store has loaded, and the API answering that run's reloads with `reloadsAs`. */
async function killSwitch(run: RunDetail = RUNNING, reloadsAs: RunDetail = run) {
  api.reply('GET', `/api/runs/${run.run_id}`, { status: 200, json: run })
  api.reply('GET', `/api/runs/${run.run_id}/events`, { status: 200, json: [] })
  const store = useRunDetailStore()
  await store.fetchRun(run.run_id)
  api.reply('GET', `/api/runs/${run.run_id}`, { status: 200, json: reloadsAs })
  const wrapper = mount(Page, {
    global: { plugins: [pinia, [PrimeVue, { theme: 'none' }]], stubs: { teleport: true } },
    attachTo: document.body,
  })
  return { wrapper, store }
}

const trigger = (wrapper: VueWrapper) => wrapper.find('.kill-switch > button')
const dialog = (wrapper: VueWrapper) => wrapper.find('[role="dialog"]')
const dialogButton = (wrapper: VueWrapper, label: string) =>
  dialog(wrapper)
    .findAll('button')
    .find((button) => button.text() === label)

/** Open the dialog and fill it in. */
async function fillIn(wrapper: VueWrapper, reason: string, name?: string) {
  await trigger(wrapper).trigger('click')
  await wrapper.find('#kill-reason').setValue(reason)
  if (name !== undefined) await wrapper.find('#kill-name').setValue(name)
}

async function confirmKill(wrapper: VueWrapper) {
  await dialogButton(wrapper, 'Kill run')?.trigger('click')
  await settle()
  await flushPromises()
}

describe('KillSwitchButton', () => {
  it.each<[RunStatus, boolean]>([
    ['pending', true],
    ['running', true],
    ['passed', false],
    ['failed', false],
    ['killed', false],
    ['error', false],
  ])('for a %s run, is shown: %s', async (status, shown) => {
    const { wrapper } = await killSwitch({ ...RUNNING, status })

    expect(trigger(wrapper).exists()).toBe(shown)
    if (shown) expect(trigger(wrapper).text()).toBe('Kill run')
  })

  it('shows "Kill requested…", disabled, while another request is stopping the run', async () => {
    const { wrapper, store } = await killSwitch()

    store.killRequested = true
    await flushPromises()

    expect(trigger(wrapper).text()).toBe('Kill requested…')
    expect(trigger(wrapper).attributes('disabled')).toBeDefined()
  })

  it('opens with an empty reason, the name last used in this browser, and no old error', async () => {
    localStorage.setItem('ocmer.operatorName', 'dana')
    const { wrapper, store } = await killSwitch()
    store.killError = 'An old kill error'

    await trigger(wrapper).trigger('click')

    expect(dialog(wrapper).exists()).toBe(true)
    expect(dialog(wrapper).text()).toContain('Kill run run-0005?')
    expect((wrapper.find('#kill-reason').element as HTMLTextAreaElement).value).toBe('')
    expect((wrapper.find('#kill-name').element as HTMLInputElement).value).toBe('dana')
    expect(wrapper.find('.kill-error').exists()).toBe(false)
  })

  it("keeps Kill run disabled until there's a reason; spaces only don't count", async () => {
    const { wrapper } = await killSwitch()
    await trigger(wrapper).trigger('click')

    expect(dialogButton(wrapper, 'Kill run')?.attributes('disabled')).toBeDefined()
    await wrapper.find('#kill-reason').setValue('   ')
    expect(dialogButton(wrapper, 'Kill run')?.attributes('disabled')).toBeDefined()
    await wrapper.find('#kill-reason').setValue('Wrong target')
    expect(dialogButton(wrapper, 'Kill run')?.attributes('disabled')).toBeUndefined()
  })

  it('sends the trimmed reason and name, remembers the name, and goes once the run reloads as killed', async () => {
    const { wrapper } = await killSwitch(RUNNING, KILLED)
    api.reply(...KILL, ACCEPTED)
    await fillIn(wrapper, '  Wrong target  ', ' dana ')

    await confirmKill(wrapper)

    expect(api.calls.filter((call) => call.method === 'POST').map((call) => call.body)).toEqual([
      { reason: 'Wrong target', requested_by: 'dana' },
    ])
    expect(localStorage.getItem('ocmer.operatorName')).toBe('dana')
    expect(dialog(wrapper).exists()).toBe(false)
    expect(wrapper.find('.kill-switch').exists()).toBe(false)
  })

  it('sends no name when none is given, so the API records "operator"', async () => {
    const { wrapper } = await killSwitch(RUNNING, KILLED)
    api.reply(...KILL, ACCEPTED)
    await fillIn(wrapper, 'Wrong target', '')

    await confirmKill(wrapper)

    expect(api.calls.find((call) => call.method === 'POST')?.body).toEqual({ reason: 'Wrong target' })
  })

  it("stays open with the API's message when the run's environment can't be reached (502), and the run stays active", async () => {
    const message =
      "The run's environment couldn't be reached, so the run wasn't stopped. Check that Docker is running, then try again."
    const { wrapper } = await killSwitch()
    api.reply(...KILL, { status: 502, json: { detail: message } })
    await fillIn(wrapper, 'Wrong target')

    await confirmKill(wrapper)

    expect(dialog(wrapper).exists()).toBe(true)
    expect(wrapper.find('.kill-error').text()).toBe(message)
    expect(trigger(wrapper).text()).toBe('Kill run')
    expect(dialogButton(wrapper, 'Kill run')?.attributes('disabled')).toBeUndefined()
  })

  it("keeps the API's message readable after the run reloads as finished (409), with Kill run disabled", async () => {
    const detail = 'Run run-0005 is passed; only pending or running runs can be killed'
    const { wrapper } = await killSwitch(RUNNING, { ...RUNNING, status: 'passed' })
    api.reply(...KILL, { status: 409, json: { detail } })
    await fillIn(wrapper, 'Wrong target')

    await confirmKill(wrapper)

    expect(dialog(wrapper).exists()).toBe(true)
    expect(wrapper.find('.kill-error').text()).toBe(detail)
    expect(trigger(wrapper).exists()).toBe(false)
    expect(dialogButton(wrapper, 'Kill run')?.attributes('disabled')).toBeDefined()
  })

  it('says the backend is down when no answer arrives', async () => {
    const { wrapper } = await killSwitch()
    api.reply(...KILL, 'no answer')
    await fillIn(wrapper, 'Wrong target')

    await confirmKill(wrapper)

    expect(wrapper.find('.kill-error').text()).toBe(NO_BACKEND)
    expect(dialog(wrapper).exists()).toBe(true)
  })

  it("stays busy, and can't be closed, until the kill is answered and the run has reloaded", async () => {
    const { wrapper } = await killSwitch(RUNNING, KILLED)
    const answerKill = api.hold(...KILL, ACCEPTED)
    const answerReload = api.hold('GET', '/api/runs/run-0005', { status: 200, json: KILLED })
    await fillIn(wrapper, 'Wrong target')

    await dialogButton(wrapper, 'Kill run')?.trigger('click')
    await settle()
    const busy = () => ({
      cancel: dialogButton(wrapper, 'Cancel')?.attributes('disabled') !== undefined,
      kill: dialogButton(wrapper, 'Kill run')?.attributes('disabled') !== undefined,
      closable: dialog(wrapper).find('[aria-label="Close"]').exists(),
    })
    expect(busy()).toEqual({ cancel: true, kill: true, closable: false })

    await answerKill()
    expect(busy()).toEqual({ cancel: true, kill: true, closable: false })

    await answerReload()
    await flushPromises()
    expect(dialog(wrapper).exists()).toBe(false)
  })

  it("still works when this browser's storage is blocked", async () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('Storage is blocked')
    })
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('Storage is blocked')
    })
    const { wrapper } = await killSwitch(RUNNING, KILLED)
    api.reply(...KILL, ACCEPTED)

    await trigger(wrapper).trigger('click')
    expect((wrapper.find('#kill-name').element as HTMLInputElement).value).toBe('')
    await wrapper.find('#kill-reason').setValue('Wrong target')
    await wrapper.find('#kill-name').setValue('dana')
    await confirmKill(wrapper)

    expect(api.calls.find((call) => call.method === 'POST')?.body).toEqual({ reason: 'Wrong target', requested_by: 'dana' })
    expect(dialog(wrapper).exists()).toBe(false)
  })
})

// Unit tests for the System page's whole-page states (5.11.2): no ranges, and Docker out of reach.
// Neither can be shown from the mock fixtures, and the MVP acceptance session (5.6.6) couldn't show
// "no ranges" on a real computer that had a range. The page is mounted with the real store and the
// API as a fake fetch (src/__tests__/fakeApi.ts).
import { afterEach, beforeEach, expect, it } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import PrimeVue from 'primevue/config'
import { createMemoryHistory, createRouter } from 'vue-router'

import { fakeApi, settle, type FakeApi } from '@/__tests__/fakeApi'
import SystemView from '@/views/SystemView.vue'

enableAutoUnmount(afterEach)

let api: FakeApi
let pinia: Pinia

beforeEach(() => {
  pinia = createPinia()
  setActivePinia(pinia)
  api = fakeApi()
  api.reply('GET', '/api/ollama/status', {
    status: 200,
    json: { connected: true, model: 'llama3.2:3b', model_available: true },
  })
  api.reply('GET', '/api/scenarios/approval-counts', {
    status: 200,
    json: { approved: 3, pending_approval: 1, rejected: 0 },
  })
})

afterEach(() => {
  expect(api.unanswered).toEqual([])
})

/** The System page, loaded. */
async function page() {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/system', name: 'system', component: SystemView },
      { path: '/runs/:runId', name: 'run-detail', component: { template: '<p>Run</p>' } },
      { path: '/scenarios', name: 'scenarios', component: { template: '<p>Scenarios</p>' } },
    ],
  })
  await router.push('/system')
  const wrapper = mount(SystemView, {
    global: { plugins: [pinia, router, [PrimeVue, { theme: 'none' }]], stubs: { teleport: true } },
  })
  await settle()
  await flushPromises()
  return wrapper
}

it('says there are no ranges when there are none', async () => {
  api.reply('GET', '/api/ranges', { status: 200, json: [] })

  const wrapper = await page()

  expect(wrapper.text()).toContain("No ranges right now. A range appears here once it's created.")
  // The other panels load on their own.
  expect(wrapper.text()).toContain('llama3.2:3b')
})

it("says Docker can't be reached, and the rest of the page still works", async () => {
  const detail =
    "Docker couldn't be reached, so the ranges can't be shown. Check that Docker is running and that the backend has access to it, then try again."
  api.reply('GET', '/api/ranges', { status: 502, json: { detail } })

  const wrapper = await page()

  expect(wrapper.text()).toContain(detail)
  // No table and no "no ranges" message, since the ranges are unknown rather than none.
  expect(wrapper.find('table').exists()).toBe(false)
  expect(wrapper.text()).not.toContain('No ranges right now')
  expect(wrapper.text()).toContain('llama3.2:3b')
  // Nothing on the page can change a range: Refresh and Try again only reload.
  const buttons = wrapper.findAll('button').map((button) => button.text())
  expect(buttons.every((text) => /^(Refresh|Try again)$/.test(text.trim()))).toBe(true)
})

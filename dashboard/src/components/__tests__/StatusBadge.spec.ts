// Unit tests for StatusBadge (5.2.4), task 5.6.1: the label and color for every run status.
import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import PrimeVue from 'primevue/config'
import Tag from 'primevue/tag'

import type { RunStatus } from '@/api/types'
import StatusBadge from '@/components/StatusBadge.vue'

function badge(status: RunStatus) {
  const wrapper = mount(StatusBadge, { props: { status }, global: { plugins: [[PrimeVue, { theme: 'none' }]] } })
  const tag = wrapper.findComponent(Tag)
  return { text: wrapper.text(), severity: tag.props('severity'), icon: tag.props('icon') }
}

describe('StatusBadge', () => {
  it.each<[RunStatus, string, string]>([
    ['pending', 'Pending', 'secondary'],
    ['running', 'Running', 'info'],
    ['passed', 'Passed', 'success'],
    ['failed', 'Failed', 'danger'],
    ['error', 'Error', 'warn'],
    ['killed', 'Killed', 'contrast'],
  ])('shows a %s run as "%s" in the %s color', (status, label, severity) => {
    const shown = badge(status)

    expect(shown.text).toBe(label)
    expect(shown.severity).toBe(severity)
  })

  it('spins only for a running run', () => {
    expect(badge('running').icon).toBe('pi pi-spin pi-spinner')
    for (const status of ['pending', 'passed', 'failed', 'error', 'killed'] as const) {
      expect(badge(status).icon).toBeUndefined()
    }
  })

  it("shows a status this dashboard doesn't know as it is, in gray", () => {
    const shown = badge('paused' as RunStatus)

    expect(shown.text).toBe('paused')
    expect(shown.severity).toBe('secondary')
  })
})

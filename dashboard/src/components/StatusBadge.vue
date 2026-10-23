<script setup lang="ts">
// Colored label for a run's status (task 5.2.4). Used wherever a run status is shown: the runs
// list table (5.2.3), the run detail header (5.3.4) and the kill switch's active-run check (5.4.2).
//
// Usage: <StatusBadge :status="run.status" />
//
// It wraps PrimeVue's Tag component, whose "severity" sets the color from the Aura theme, so the
// colors follow the theme instead of being hard-coded here.
import { computed } from 'vue'
import Tag, { type TagProps } from 'primevue/tag'

import type { RunStatus } from '@/api/types'

const props = defineProps<{ status: RunStatus }>()

interface Badge {
  label: string
  severity: TagProps['severity']
  icon?: string
}

// One badge per status. Typing this as a Record means the type check fails if a status is added
// to RunStatus (api/types.ts) without a badge here.
const BADGES: Record<RunStatus, Badge> = {
  pending: { label: 'Pending', severity: 'secondary' }, // gray: not started yet
  running: { label: 'Running', severity: 'info', icon: 'pi pi-spin pi-spinner' }, // blue, spinning: active
  passed: { label: 'Passed', severity: 'success' }, // green
  failed: { label: 'Failed', severity: 'danger' }, // red: a test case failed
  error: { label: 'Error', severity: 'warn' }, // orange: the system failed, not a test case
  killed: { label: 'Killed', severity: 'contrast' }, // dark: stopped by an operator
}

// If the API ever sends a status this version of the dashboard doesn't know, show it as-is in
// gray rather than breaking the page.
const badge = computed<Badge>(() => BADGES[props.status] ?? { label: props.status, severity: 'secondary' })
</script>

<template>
  <Tag :value="badge.label" :severity="badge.severity" :icon="badge.icon" />
</template>

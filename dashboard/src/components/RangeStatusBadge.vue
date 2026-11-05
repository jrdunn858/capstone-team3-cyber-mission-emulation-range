<script setup lang="ts">
// Colored label for the status of a range or one of its containers (task 5.11.2), on the System
// page's table and details panel.
//
// Usage: <RangeStatusBadge :status="range.status" />
//
// Like StatusBadge, it wraps PrimeVue's Tag, so the colors follow the theme.
import { computed } from 'vue'
import Tag, { type TagProps } from 'primevue/tag'

import type { RangeStatus } from '@/api/types'

// A string, not a RangeStatus, because a container's status can be Docker's own word for its state.
const props = defineProps<{ status: string }>()

interface Badge {
  label: string
  severity: TagProps['severity']
}

// One badge per status. Typing this as a Record means the type check fails if a status is added
// to RangeStatus (api/types.ts) without a badge here.
const BADGES: Record<RangeStatus, Badge> = {
  running: { label: 'Running', severity: 'info' }, // blue, like a running run
  created: { label: 'Created', severity: 'secondary' }, // gray: not started yet
  stopped: { label: 'Stopped', severity: 'secondary' }, // gray
  partial: { label: 'Partial', severity: 'warn' }, // orange: container states are mixed
  missing: { label: 'Missing', severity: 'warn' }, // orange: listed, but nothing is there
}

// Any other word, such as Docker's "restarting", is shown as-is in gray.
const badge = computed<Badge>(
  () => BADGES[props.status as RangeStatus] ?? { label: props.status, severity: 'secondary' },
)
</script>

<template>
  <Tag :value="badge.label" :severity="badge.severity" />
</template>

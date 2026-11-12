<script setup lang="ts">
// Colored label for a saved scenario's approval status (task 5.5.6), on the Scenarios page and a
// scenario's page. Built like StatusBadge, with the System page's wording for each status.
//
// Usage: <ApprovalBadge :status="scenario.approval_status" />
import { computed } from 'vue'
import Tag, { type TagProps } from 'primevue/tag'

import type { ApprovalStatus } from '@/api/types'

const props = defineProps<{ status: ApprovalStatus }>()

interface Badge {
  label: string
  severity: TagProps['severity']
}

// One badge per status. Typing this as a Record means the type check fails if a status is added
// to ApprovalStatus (api/types.ts) without a badge here.
const BADGES: Record<ApprovalStatus, Badge> = {
  approved: { label: 'Approved', severity: 'success' }, // green: can be run
  pending_approval: { label: 'Waiting for approval', severity: 'warn' }, // orange: needs a person
  rejected: { label: 'Rejected', severity: 'danger' }, // red: can never be run
}

// A status this version of the dashboard doesn't know is shown as-is in gray.
const badge = computed<Badge>(() => BADGES[props.status] ?? { label: props.status, severity: 'secondary' })
</script>

<template>
  <Tag :value="badge.label" :severity="badge.severity" />
</template>

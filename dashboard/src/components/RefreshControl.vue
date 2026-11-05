<script setup lang="ts">
// Refresh button with the time of the last load, at the right of a page's title row. Used by the runs
// list, the run detail page and the System page, whose data doesn't update by itself.
//
// Usage: <RefreshControl :checked-at="checkedAt" :loading="loading" @refresh="store.fetchRuns()" />
//
// The page decides what Refresh reloads; this component only shows the time and reports the click.
import Button from 'primevue/button'

import { formatTime, formatUtc } from '@/utils/format'

defineProps<{
  /** When the page's data last loaded, as an ISO timestamp, or null if it hasn't. */
  checkedAt: string | null
  /** True while a reload is in progress. */
  loading: boolean
}>()

const emit = defineEmits<{
  /** Refresh was clicked. */
  refresh: []
}>()
</script>

<template>
  <div class="refresh">
    <!-- Local time, with the exact UTC time on hover. -->
    <span v-if="checkedAt" class="checked" :title="formatUtc(checkedAt)">
      Checked at {{ formatTime(checkedAt) }}
    </span>
    <Button
      label="Refresh"
      icon="pi pi-refresh"
      size="small"
      severity="secondary"
      :loading="loading"
      @click="emit('refresh')"
    />
  </div>
</template>

<style scoped>
.refresh {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.5rem 0.75rem;
}

.checked {
  font-size: 0.875rem;
  color: var(--p-text-muted-color);
}
</style>

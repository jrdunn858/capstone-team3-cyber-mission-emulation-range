<script setup lang="ts">
// Scenario counts panel (task 5.11.3), on the System page: how many saved scenarios are approved,
// waiting for approval and rejected.
//
// Usage:
//   <ScenarioCountsPanel :counts="approvalCounts" :loading="approvalCountsLoading"
//                        :error="approvalCountsError" @retry="store.fetchApprovalCounts()" />
//
// The counts load separately from the rest of the page (see stores/system.ts). The page loads them;
// this component only shows them and reports Try again.
import type { ApprovalCounts } from '@/api/types'
import ErrorMessage from '@/components/ErrorMessage.vue'

defineProps<{
  /** The counts, or null before they load and after a failed load. */
  counts: ApprovalCounts | null
  /** True while the counts are loading. */
  loading: boolean
  /** Why the counts failed to load, or null. */
  error: string | null
}>()

const emit = defineEmits<{
  /** Try again was clicked. */
  retry: []
}>()
</script>

<template>
  <section class="status-panel">
    <h2>
      Saved scenarios
      <span v-if="loading" class="pi pi-spin pi-spinner spinner" role="status" aria-label="Checking" />
    </h2>

    <ErrorMessage v-if="error" :message="error" :loading="loading" @retry="emit('retry')" />

    <dl v-else-if="counts" class="counts">
      <div>
        <dt>Approved</dt>
        <dd>{{ counts.approved }}</dd>
      </div>
      <div>
        <dt>Waiting for approval</dt>
        <dd>{{ counts.pending_approval }}</dd>
      </div>
      <div>
        <dt>Rejected</dt>
        <dd>{{ counts.rejected }}</dd>
      </div>
    </dl>

    <p v-else class="checking">Checking…</p>
  </section>
</template>

<style scoped>
/* Same look as the fields on the run detail page. */
.status-panel {
  padding: 1rem 1.25rem;
  background: var(--p-content-background);
  border: 1px solid var(--p-content-border-color);
  border-radius: var(--p-content-border-radius);
}

/* The spinner sits beside the heading while a refresh keeps the current values on screen. */
.status-panel h2 {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  margin: 0 0 0.75rem;
  font-size: 1rem;
}

.spinner {
  font-size: 0.875rem;
  color: var(--p-text-muted-color);
}

.counts {
  display: flex;
  flex-wrap: wrap;
  gap: 0.75rem 2rem;
  margin: 0;
}

.counts dt {
  font-size: 0.875rem;
  color: var(--p-text-muted-color);
  margin-bottom: 0.25rem;
}

.counts dd {
  margin: 0;
  font-size: 1.25rem;
  font-weight: 600;
}

.checking {
  margin: 0;
  color: var(--p-text-muted-color);
}
</style>

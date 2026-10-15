<script setup lang="ts">
// Run detail page (task 5.3.4): the header for one run, with its status, scenario, target
// template, start and end time, and duration. The test case results (5.3.5), measurements
// (5.3.6) and event log (5.3.7) go below the header, and the kill switch (5.4.2) goes in the
// title row.
//
// The run comes from the run detail store (5.3.3), which loads it from the API, or from the mock
// fixtures in mock mode. While it loads, if loading fails, or if no run has this ID, the page
// shows a loading, error or "not found" state instead.
import { watch } from 'vue'
import { storeToRefs } from 'pinia'
import Button from 'primevue/button'
import Message from 'primevue/message'
import ProgressSpinner from 'primevue/progressspinner'

import StatusBadge from '@/components/StatusBadge.vue'
import { useRunDetailStore } from '@/stores/runDetail'
import { formatDateTime, formatDuration, formatUtc } from '@/utils/format'

// The run ID from the URL (/runs/:runId), passed in by the router.
const props = defineProps<{ runId: string }>()

const store = useRunDetailStore()
// storeToRefs keeps the state reactive when it is pulled out of the store.
const { run, loading, error, notFound } = storeToRefs(store)

// Load the run when the page opens and whenever the run ID in the URL changes. Vue reuses this
// page when going from one run straight to another, so loading only when the page opens would
// keep showing the first run. Durations of running runs are as of this load.
watch(
  () => props.runId,
  (runId) => store.fetchRun(runId),
  { immediate: true },
)
</script>

<template>
  <RouterLink :to="{ name: 'runs' }" class="back-link">
    <span class="pi pi-arrow-left" aria-hidden="true" /> All runs
  </RouterLink>

  <!-- Not found: the API says no run has this ID. -->
  <template v-if="notFound">
    <h1>Run not found</h1>
    <p>There is no run with the ID <strong>{{ runId }}</strong>.</p>
  </template>

  <!-- Error: the run couldn't be loaded. Try again reloads it; the message stays until the new
       request finishes. -->
  <template v-else-if="error">
    <h1>Run {{ runId }}</h1>
    <Message severity="error" icon="pi pi-exclamation-circle">
      <div class="error-content">
        <span>{{ error }}</span>
        <Button
          label="Try again"
          size="small"
          severity="secondary"
          :loading="loading"
          @click="store.fetchRun(runId)"
        />
      </div>
    </Message>
  </template>

  <!-- Loading: the run hasn't arrived yet. A refresh of the same run keeps it on screen instead. -->
  <div v-else-if="!run" class="loading">
    <ProgressSpinner stroke-width="4" aria-label="Loading run" class="spinner" />
  </div>

  <template v-else>
    <!-- Title row: run ID and status. The kill switch (5.4.2) goes at the right end. -->
    <div class="title-row">
      <h1>Run {{ run.run_id }}</h1>
      <StatusBadge :status="run.status" />
    </div>

    <!-- A run that hasn't started or ended yet shows "—" for those times. Times are in the
         viewer's local time, with the exact UTC time on hover. -->
    <dl class="run-fields">
      <div>
        <dt>Scenario</dt>
        <dd :title="run.scenario_id">{{ run.scenario_name }}</dd>
      </div>
      <div>
        <dt>Target template</dt>
        <dd>{{ run.target_template }}</dd>
      </div>
      <div>
        <dt>Started</dt>
        <dd :title="formatUtc(run.started_at)">{{ formatDateTime(run.started_at) }}</dd>
      </div>
      <div>
        <dt>Ended</dt>
        <dd :title="formatUtc(run.ended_at)">{{ formatDateTime(run.ended_at) }}</dd>
      </div>
      <div>
        <dt>Duration</dt>
        <dd>{{ formatDuration(run.duration_seconds) }}</dd>
      </div>
    </dl>
  </template>
</template>

<style scoped>
.back-link {
  display: inline-flex;
  align-items: center;
  gap: 0.375rem;
}

.title-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.75rem;
}

/* Fields side by side, wrapping onto more rows in narrow windows. Styled like the runs table. */
.run-fields {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(11rem, 1fr));
  gap: 1rem 2rem;
  margin: 0;
  padding: 1rem 1.25rem;
  background: var(--p-content-background);
  border: 1px solid var(--p-content-border-color);
  border-radius: var(--p-content-border-radius);
}

.run-fields dt {
  font-size: 0.875rem;
  color: var(--p-text-muted-color);
  margin-bottom: 0.25rem;
}

.run-fields dd {
  margin: 0;
}

/* Error text on the left, Try again on the right (wrapping below it in narrow windows). */
.error-content {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.75rem 1rem;
}

.loading {
  display: flex;
  justify-content: center;
  padding: 3rem 0;
}

.spinner {
  width: 2.5rem;
  height: 2.5rem;
}
</style>

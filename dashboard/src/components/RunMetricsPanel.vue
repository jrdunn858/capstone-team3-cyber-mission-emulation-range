<script setup lang="ts">
// Run measurements panel (task 5.3.6), shown on the run detail page (5.3.4) under the header:
// the run's peak CPU and memory use and whether its environment was cleaned up afterwards.
// Duration is left out because the header above already shows it.
//
// The run pipeline measures a run from when its environment is up until it's finished, and saves
// the peaks as they rise (5.14.2), so an active run can already have them.
//
// Usage: <RunMetricsPanel :run="run" />
import { computed } from 'vue'
import Tag from 'primevue/tag'

import type { RunDetail } from '@/api/types'
import { formatCpu, formatMemory } from '@/utils/format'

const props = defineProps<{ run: RunDetail }>()

/** Shown for a measurement the API reports as null on a finished run. */
const NOT_RECORDED = 'Not recorded'

/** Shown instead while the run is active, since it may still be measured. */
const NOT_MEASURED_YET = 'Not measured yet'

// The cleanup check runs after teardown, so a pending or running run hasn't been checked yet.
const isActive = computed(() => props.run.status === 'pending' || props.run.status === 'running')

/** What a null measurement says. */
const missing = computed(() => (isActive.value ? NOT_MEASURED_YET : NOT_RECORDED))

const cpu = computed(() =>
  props.run.peak_cpu_percent === null ? missing.value : formatCpu(props.run.peak_cpu_percent),
)

const memory = computed(() =>
  props.run.peak_memory_mb === null ? missing.value : formatMemory(props.run.peak_memory_mb),
)
</script>

<template>
  <section class="metrics">
    <h2>Measurements</h2>
    <dl class="metric-fields">
      <div>
        <dt>Peak CPU</dt>
        <dd>
          {{ cpu }}
          <span v-if="run.peak_cpu_percent !== null" class="hint">(100% = 1 core)</span>
        </dd>
      </div>
      <div>
        <dt>Peak memory</dt>
        <dd>{{ memory }}</dd>
      </div>
      <div class="cleanup">
        <dt>Cleanup</dt>
        <dd>
          <Tag v-if="run.cleanup_status === 'verified'" value="Verified" severity="success" />
          <template v-else-if="run.cleanup_status === 'failed'">
            <Tag value="Failed" severity="danger" />
            <!-- What was left behind, so the operator knows what to remove. -->
            <p v-if="run.cleanup_error" class="cleanup-error">{{ run.cleanup_error }}</p>
          </template>
          <template v-else>{{ isActive ? 'Not checked yet' : NOT_RECORDED }}</template>
        </dd>
      </div>
    </dl>
  </section>
</template>

<style scoped>
.metrics {
  margin-top: 2rem;
}

.metrics h2 {
  margin: 0 0 0.75rem;
  font-size: 1.25rem;
}

/* Same look as the header's fields on the run detail page. */
.metric-fields {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(11rem, 1fr));
  gap: 1rem 2rem;
  margin: 0;
  padding: 1rem 1.25rem;
  background: var(--p-content-background);
  border: 1px solid var(--p-content-border-color);
  border-radius: var(--p-content-border-radius);
}

.metric-fields dt {
  font-size: 0.875rem;
  color: var(--p-text-muted-color);
  margin-bottom: 0.25rem;
}

.metric-fields dd {
  margin: 0;
}

/* The cleanup error can be long, so give the cleanup field the rest of the row. */
.cleanup {
  grid-column: span 2;
}

.hint {
  color: var(--p-text-muted-color);
  font-size: 0.875rem;
}

/* Red like the Failed tag: a darker shade on white, a lighter one in dark mode. */
.cleanup-error {
  margin: 0.5rem 0 0;
  color: var(--p-red-600);
  overflow-wrap: anywhere;
}

@media (prefers-color-scheme: dark) {
  .cleanup-error {
    color: var(--p-red-400);
  }
}
</style>

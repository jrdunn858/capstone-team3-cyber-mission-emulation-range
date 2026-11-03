<script setup lang="ts">
// Kill record panel (task 5.4.3), shown on the run detail page (5.3.4) under the header when an
// operator killed the run: who killed it, when the kill was requested and why. The results up to
// the kill are in the test case table and event log below it, where test cases that hadn't run
// are "Not run".
//
// Usage: <KillRecordPanel :run="run" />
//
// The kill endpoint saves the kill record before it tears the run's environment down (5.4.1), so
// a pending or running run has one for the few seconds a kill takes; the panel then says the kill
// is in progress. For any other run it shows nothing.
import { computed } from 'vue'
import Message from 'primevue/message'

import type { RunDetail } from '@/api/types'
import { formatDateTime, formatUtc } from '@/utils/format'

const props = defineProps<{ run: RunDetail }>()

/** Shown for a kill field the API reports as null, which a killed run shouldn't have. */
const NOT_RECORDED = 'Not recorded'

const killed = computed(() => props.run.status === 'killed')

/** The run is still active but already has a kill record, so a kill is in progress. */
const killing = computed(() => {
  const active = props.run.status === 'pending' || props.run.status === 'running'
  return active && props.run.killed_at !== null
})
</script>

<template>
  <section v-if="killed || killing" class="kill-record">
    <h2>{{ killed ? 'Kill record' : 'Kill in progress' }}</h2>

    <!-- A kill that is still in progress after a minute has most likely stopped (for example, the
         server restarted mid-kill), and the API lets a new kill request take it over. -->
    <Message v-if="killing" severity="info" icon="pi pi-power-off" class="in-progress">
      This run is being stopped. Reload the page to see the result. If it's still active after a
      minute, kill it again.
    </Message>

    <dl class="kill-fields">
      <div>
        <dt>{{ killed ? 'Killed by' : 'Requested by' }}</dt>
        <dd>
          {{ run.killed_by ?? NOT_RECORDED }}
          <!-- The name is what the operator typed; there are no user accounts yet. -->
          <span v-if="run.killed_by !== null" class="hint">(not verified)</span>
        </dd>
      </div>
      <div>
        <!-- When the kill was requested. The header's Ended is when the teardown finished. -->
        <dt>Kill requested</dt>
        <dd :title="formatUtc(run.killed_at)">
          {{ run.killed_at === null ? NOT_RECORDED : formatDateTime(run.killed_at) }}
        </dd>
      </div>
      <div class="reason">
        <dt>Reason</dt>
        <dd>{{ run.kill_reason ?? NOT_RECORDED }}</dd>
      </div>
    </dl>
  </section>
</template>

<style scoped>
.kill-record {
  margin-top: 2rem;
}

.kill-record h2 {
  margin: 0 0 0.75rem;
  font-size: 1.25rem;
}

.in-progress {
  margin-bottom: 0.75rem;
}

/* Same look as the header's fields on the run detail page. */
.kill-fields {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(11rem, 1fr));
  gap: 1rem 2rem;
  margin: 0;
  padding: 1rem 1.25rem;
  background: var(--p-content-background);
  border: 1px solid var(--p-content-border-color);
  border-radius: var(--p-content-border-radius);
}

.kill-fields dt {
  font-size: 0.875rem;
  color: var(--p-text-muted-color);
  margin-bottom: 0.25rem;
}

/* A name or reason can be one long word, so let it break anywhere rather than overflow. */
.kill-fields dd {
  margin: 0;
  overflow-wrap: anywhere;
}

/* The reason can be up to 500 characters with line breaks, so it gets a row of its own and keeps
   them. */
.reason {
  grid-column: 1 / -1;
}

.reason dd {
  white-space: pre-line;
}

.hint {
  color: var(--p-text-muted-color);
  font-size: 0.875rem;
}
</style>

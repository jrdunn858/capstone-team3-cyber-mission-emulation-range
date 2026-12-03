<script setup lang="ts">
// Event log panel (task 5.3.7), at the bottom of the run detail page (5.3.4): the attacker
// actions recorded during the run, oldest first, each with its time, test case and detail.
//
// Usage:
//   <EventLogPanel :events="events" :loading="eventsLoading" :error="eventsError"
//                  @retry="store.fetchEvents(runId)" />
//
// Events load separately from the run (see stores/runDetail.ts), so this panel has its own
// loading and error states, and a failure here doesn't hide the rest of the page. The page
// loads the events; this component only shows them and reports Try again.
import Column from 'primevue/column'
import DataTable from 'primevue/datatable'
import ProgressSpinner from 'primevue/progressspinner'

import type { AttackerEvent } from '@/api/types'
import ErrorMessage from '@/components/ErrorMessage.vue'
import { actionText } from '@/utils/attackerEvents'
import { EMPTY, formatTime, formatUtc } from '@/utils/format'

defineProps<{
  /** The run's events, oldest first, as the API returns them. */
  events: AttackerEvent[]
  /** True while the events are loading. */
  loading: boolean
  /** Why the events failed to load, or null. */
  error: string | null
}>()

const emit = defineEmits<{
  /** Try again was clicked. */
  retry: []
}>()
</script>

<template>
  <section class="events">
    <div class="heading">
      <h2>Event log</h2>
      <!-- The count, once loaded. With no events, the table's "No events recorded." says it. -->
      <span v-if="!error && events.length > 0" class="summary">
        {{ events.length }} {{ events.length === 1 ? 'event' : 'events' }}
      </span>
    </div>

    <!-- Error: the events couldn't be loaded. Try again reloads only the events. -->
    <ErrorMessage v-if="error" :message="error" :loading="loading" @retry="emit('retry')" />

    <!-- Loading: only while there is nothing to show yet, so a refresh doesn't flash. -->
    <div v-else-if="loading && events.length === 0" class="loading">
      <ProgressSpinner stroke-width="4" aria-label="Loading events" class="spinner" />
    </div>

    <!-- Rows stay in the API's order, oldest first, with no sorting. The table scrolls inside
         the panel so a long log doesn't make the whole page long. -->
    <DataTable v-else :value="events" scrollable scroll-height="24rem">
      <Column field="timestamp" header="Time">
        <!-- Local time with seconds; the full date and exact UTC time on hover. -->
        <template #body="{ data }: { data: AttackerEvent }">
          <span :title="formatUtc(data.timestamp)" class="nowrap">{{ formatTime(data.timestamp) }}</span>
        </template>
      </Column>
      <Column field="test_case_id" header="Test case">
        <template #body="{ data }: { data: AttackerEvent }">
          <span class="nowrap">{{ data.test_case_id ?? EMPTY }}</span>
        </template>
      </Column>
      <Column field="action" header="Action">
        <!-- In plain words ("Ran a command"); the API's own name for the kind of action on hover. -->
        <template #body="{ data }: { data: AttackerEvent }">
          <span :title="data.action">{{ actionText(data.action) }}</span>
        </template>
      </Column>
      <Column field="detail" header="Detail">
        <template #body="{ data }: { data: AttackerEvent }">
          {{ data.detail ?? EMPTY }}
        </template>
      </Column>

      <template #empty>No events recorded.</template>
    </DataTable>
  </section>
</template>

<style scoped>
.events {
  margin-top: 2rem;
}

/* Heading on the left, event count next to it (below it in narrow windows). */
.heading {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 0.25rem 1rem;
  margin-bottom: 0.75rem;
}

.heading h2 {
  margin: 0;
  font-size: 1.25rem;
}

.summary {
  color: var(--p-text-muted-color);
}

.nowrap {
  white-space: nowrap;
}

.loading {
  display: flex;
  justify-content: center;
  padding: 2rem 0;
}

.spinner {
  width: 2rem;
  height: 2rem;
}
</style>

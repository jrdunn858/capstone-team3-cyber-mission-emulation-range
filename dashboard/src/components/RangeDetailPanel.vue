<script setup lang="ts">
// Range details panel (task 5.11.2), under the ranges table on the System page: the selected range's
// containers, network and times, with its current CPU and memory while it's running. A flagged range
// also says what to do: kill its run if the run is still active, or otherwise the command that removes
// it. The page only shows that command: nothing here can change a range.
//
// Usage:
//   <RangeDetailPanel :range-id="selectedId" :range="selected" :loading="selectedLoading"
//                     :error="selectedError" :not-found="selectedNotFound"
//                     @retry="store.fetchSelected()" />
//
// The details load separately from the table (see stores/system.ts), so this panel has its own
// loading and error states. The page loads the details; this component only shows them and reports
// Try again.
import { computed } from 'vue'
import Message from 'primevue/message'
import ProgressSpinner from 'primevue/progressspinner'
import Tag from 'primevue/tag'

import type { RangeDetail } from '@/api/types'
import ErrorMessage from '@/components/ErrorMessage.vue'
import RangeStatusBadge from '@/components/RangeStatusBadge.vue'
import { formatCpu, formatDateTime, formatMemory, formatUtc } from '@/utils/format'

const props = defineProps<{
  /** The selected range's ID, known before its details load. */
  rangeId: string
  /** Its details, or null until they load. */
  range: RangeDetail | null
  /** True while the details are loading. */
  loading: boolean
  /** Why the details failed to load, or null. */
  error: string | null
  /** True when the API says this range no longer exists. */
  notFound: boolean
}>()

const emit = defineEmits<{
  /** Try again was clicked. */
  retry: []
}>()

/** Shown for a running range the API couldn't measure. */
const NOT_MEASURED = "Couldn't be measured"

// Run in the backend container as run-backend.ps1 starts it, like the README's "Sample runs" commands.
const destroyCommand = computed(
  () =>
    `docker exec ocmer-backend docker-entrypoint.sh python /repo/backend/scripts/destroy_range.py ${props.rangeId}`,
)

const times = computed(() => [
  { label: 'Created', value: props.range?.created_at ?? null },
  { label: 'Last started', value: props.range?.last_started_at ?? null },
  { label: 'Last stopped', value: props.range?.last_stopped_at ?? null },
])
</script>

<template>
  <section class="range-details">
    <div class="heading">
      <h3>{{ rangeId }}</h3>
      <RangeStatusBadge v-if="range" :status="range.status" />
    </div>

    <!-- Error: the details couldn't be loaded. Try again reloads only the details. -->
    <ErrorMessage v-if="error" :message="error" :loading="loading" @retry="emit('retry')" />

    <!-- Not found: the range went away after the table loaded. -->
    <p v-else-if="notFound">This range no longer exists. Refresh to update the table.</p>

    <!-- Loading: the details haven't arrived. A refresh keeps the current ones on screen instead. -->
    <div v-else-if="!range" class="loading">
      <ProgressSpinner stroke-width="4" aria-label="Loading range details" class="spinner" />
    </div>

    <template v-else>
      <!-- The table already says why it's flagged. This adds what to do about it. A run that's still
           active should be killed, which also tears this down and records why. -->
      <Message
        v-if="range.flag && range.run_id && range.run_status === 'running'"
        severity="warn"
        icon="pi pi-exclamation-triangle"
        class="notice"
      >
        {{ range.flag }} To stop the run and remove what's left of this environment, kill the run from
        <RouterLink :to="{ name: 'run-detail', params: { runId: range.run_id } }">its page</RouterLink>.
      </Message>

      <Message v-else-if="range.flag" severity="warn" icon="pi pi-exclamation-triangle" class="notice">
        {{ range.flag }} If you no longer need it, this command removes its containers and network,
        which can't be undone:
        <code class="command">{{ destroyCommand }}</code>
      </Message>

      <!-- Not flagged, as there's nothing to clean up, but its badge needs explaining. -->
      <Message
        v-else-if="range.status === 'missing'"
        severity="warn"
        icon="pi pi-exclamation-triangle"
        class="notice"
      >
        Its containers and network are gone, so there's nothing left to clean up. It stays listed until
        its entry is removed from <code>data/ranges.json</code> by hand.
      </Message>

      <dl class="range-fields">
        <div>
          <dt>Profile</dt>
          <dd>{{ range.profile }}</dd>
        </div>
        <!-- Local time, with the exact UTC time on hover. -->
        <div v-for="time in times" :key="time.label">
          <dt>{{ time.label }}</dt>
          <dd :title="formatUtc(time.value)">{{ formatDateTime(time.value) }}</dd>
        </div>
        <!-- Only a running range has anything to measure. -->
        <template v-if="range.status === 'running'">
          <div>
            <dt>CPU now</dt>
            <dd>
              {{ range.cpu_percent === null ? NOT_MEASURED : formatCpu(range.cpu_percent) }}
              <span v-if="range.cpu_percent !== null" class="hint">(100% = 1 core)</span>
            </dd>
          </div>
          <div>
            <dt>Memory now</dt>
            <dd>{{ range.memory_mb === null ? NOT_MEASURED : formatMemory(range.memory_mb) }}</dd>
          </div>
        </template>
        <div class="wide">
          <dt>Containers</dt>
          <dd>
            <ul v-if="range.containers.length > 0" class="resources">
              <li v-for="container in range.containers" :key="container.name">
                <span class="resource-name">{{ container.name }}</span>
                <RangeStatusBadge :status="container.status" />
              </li>
            </ul>
            <template v-else>None</template>
          </dd>
        </div>
        <div class="wide">
          <dt>Network</dt>
          <dd class="resources">
            <span class="resource-name">{{ range.network.name }}</span>
            <Tag
              :value="range.network.exists ? 'Exists' : 'Gone'"
              :severity="range.network.exists ? 'secondary' : 'warn'"
            />
          </dd>
        </div>
      </dl>
    </template>
  </section>
</template>

<style scoped>
.range-details {
  margin-top: 2rem;
}

.heading {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.5rem 0.75rem;
  margin-bottom: 0.75rem;
}

.heading h3 {
  margin: 0;
  font-size: 1.25rem;
  overflow-wrap: anywhere;
}

/* The theme's warning text is too pale to read on its pale background in light mode, and this notice
   has instructions and a command to copy. */
.notice {
  --p-message-warn-color: var(--p-yellow-800);
  margin-bottom: 0.75rem;
}

@media (prefers-color-scheme: dark) {
  .notice {
    --p-message-warn-color: var(--p-yellow-400);
  }
}

/* On its own line, wrapping anywhere so it never makes a narrow page scroll sideways. */
.command {
  display: block;
  margin-top: 0.5rem;
  overflow-wrap: anywhere;
}

/* Same look as the fields on the run detail page. */
.range-fields {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(11rem, 1fr));
  gap: 1rem 2rem;
  margin: 0;
  padding: 1rem 1.25rem;
  background: var(--p-content-background);
  border: 1px solid var(--p-content-border-color);
  border-radius: var(--p-content-border-radius);
}

.range-fields dt {
  font-size: 0.875rem;
  color: var(--p-text-muted-color);
  margin-bottom: 0.25rem;
}

.range-fields dd {
  margin: 0;
}

/* Containers and the network have long names, so give them the whole row. */
.wide {
  grid-column: 1 / -1;
}

.hint {
  color: var(--p-text-muted-color);
  font-size: 0.875rem;
}

ul.resources {
  display: flex;
  flex-direction: column;
  gap: 0.5rem;
  margin: 0;
  padding: 0;
  list-style: none;
}

/* A name with its status beside it, or below it in narrow windows. */
ul.resources li,
dd.resources {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.25rem 0.75rem;
}

.resource-name {
  overflow-wrap: anywhere;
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

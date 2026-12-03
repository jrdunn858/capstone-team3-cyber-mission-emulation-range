<script setup lang="ts">
// Runs list page (task 5.2.3): every run, newest first, with its scenario, target template,
// status, start time and duration. Clicking a run opens its detail page (5.3.4).
//
// The runs come from the runs store (5.2.2), which loads them from the API, or from the mock
// fixtures in mock mode. While they load, if loading fails, or if there are none, the page
// shows a loading, error or empty state instead (5.2.5).
import { onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { storeToRefs } from 'pinia'
import Column from 'primevue/column'
import DataTable, { type DataTableRowClickEvent } from 'primevue/datatable'
import ProgressSpinner from 'primevue/progressspinner'

import type { RunSummary } from '@/api/types'
import ErrorMessage from '@/components/ErrorMessage.vue'
import RefreshControl from '@/components/RefreshControl.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import { useRunsStore } from '@/stores/runs'
import { formatDateTime, formatDuration, formatUtc } from '@/utils/format'
import { isTextSelected } from '@/utils/selection'

const store = useRunsStore()
// storeToRefs keeps the state reactive when it is pulled out of the store.
const { runs, loading, error, checkedAt } = storeToRefs(store)
const router = useRouter()

// Load the runs each time the page opens, and when the operator clicks Refresh. Durations of running
// runs are as of the last load.
onMounted(() => store.fetchRuns())

/** Open the clicked run's detail page. */
function openRun(event: DataTableRowClickEvent<RunSummary>) {
  // A click on the run ID link is handled by the link itself, which also lets Ctrl+click open
  // the run in a new tab, so don't navigate a second time here.
  if ((event.originalEvent.target as HTMLElement).closest('a')) return
  if (isTextSelected()) return
  router.push({ name: 'run-detail', params: { runId: event.data.run_id } })
}
</script>

<template>
  <div class="title-row">
    <h1>Runs</h1>
    <RefreshControl :checked-at="checkedAt" :loading="loading" @refresh="store.fetchRuns()" />
  </div>

  <!-- Error: the last load failed, and the store has cleared the runs, so there is no table.
       Try again reloads; the message stays until the new request finishes. -->
  <ErrorMessage v-if="error" :message="error" :loading="loading" @retry="store.fetchRuns()" />

  <!-- Loading: only while there is nothing to show yet. When runs are already on screen, a
       refresh keeps them in place until the new list arrives, so the table doesn't flash. -->
  <div v-else-if="loading && runs.length === 0" class="loading">
    <ProgressSpinner stroke-width="4" aria-label="Loading runs" class="spinner" />
  </div>

  <!-- Rows keep the API's newest-first order until a column header is clicked. A third click
       on a header (removableSort) returns to that order. -->
  <DataTable
    v-else
    :value="runs"
    data-key="run_id"
    removable-sort
    row-hover
    :row-class="() => 'run-row'"
    @row-click="openRun"
  >
    <Column field="run_id" header="Run ID" sortable>
      <template #body="{ data }: { data: RunSummary }">
        <RouterLink :to="{ name: 'run-detail', params: { runId: data.run_id } }" class="nowrap">
          {{ data.run_id }}
        </RouterLink>
      </template>
    </Column>
    <Column field="scenario_name" header="Scenario" sortable />
    <Column field="target_template" header="Target template" sortable />
    <Column field="status" header="Status" sortable>
      <template #body="{ data }: { data: RunSummary }">
        <StatusBadge :status="data.status" />
      </template>
    </Column>
    <Column field="started_at" header="Started" sortable>
      <!-- Local time, with the exact UTC time on hover. -->
      <template #body="{ data }: { data: RunSummary }">
        <span :title="formatUtc(data.started_at)" class="nowrap">{{ formatDateTime(data.started_at) }}</span>
      </template>
    </Column>
    <Column field="duration_seconds" header="Duration" sortable>
      <template #body="{ data }: { data: RunSummary }">
        {{ formatDuration(data.duration_seconds) }}
      </template>
    </Column>

    <!-- Empty: loaded without error, but there are no runs. -->
    <template #empty>
      No runs yet. To start one, open a scenario on the
      <RouterLink :to="{ name: 'scenarios' }">Scenarios</RouterLink> page and select Run.
      <RouterLink :to="{ name: 'help' }">How OCMER works</RouterLink> shows how to load sample runs.
    </template>
  </DataTable>
</template>

<style scoped>
/* Title on the left, the check time and Refresh on the right (wrapping below in narrow windows). */
.title-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 0.5rem 1rem;
  margin-bottom: 0.5rem;
}

/* The whole row opens the run, so show it as clickable. */
:deep(.run-row) {
  cursor: pointer;
}

/* Keep run IDs and start times on one line in narrow windows. */
.nowrap {
  white-space: nowrap;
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

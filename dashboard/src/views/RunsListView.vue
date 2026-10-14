<script setup lang="ts">
// Runs list page (task 5.2.3): every run, newest first, with its scenario, target template,
// status, start time and duration. Clicking a run opens its detail page (5.3.4).
//
// The runs come from the runs store (5.2.2), which loads them from the API, or from the mock
// fixtures in mock mode. Empty, loading and error states are added in 5.2.5.
import { onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { storeToRefs } from 'pinia'
import DataTable, { type DataTableRowClickEvent } from 'primevue/datatable'
import Column from 'primevue/column'

import type { RunSummary } from '@/api/types'
import StatusBadge from '@/components/StatusBadge.vue'
import { useRunsStore } from '@/stores/runs'
import { formatDateTime, formatDuration, formatUtc } from '@/utils/format'

const store = useRunsStore()
// storeToRefs keeps runs reactive when it is pulled out of the store.
const { runs } = storeToRefs(store)
const router = useRouter()

// Load the runs each time the page opens. Durations of running runs are as of this load.
onMounted(() => store.fetchRuns())

/** Open the clicked run's detail page. */
function openRun(event: DataTableRowClickEvent<RunSummary>) {
  // A click on the run ID link is handled by the link itself, which also lets Ctrl+click open
  // the run in a new tab, so don't navigate a second time here.
  if ((event.originalEvent.target as HTMLElement).closest('a')) return
  router.push({ name: 'run-detail', params: { runId: event.data.run_id } })
}
</script>

<template>
  <h1>Runs</h1>

  <!-- Rows keep the API's newest-first order until a column header is clicked. A third click
       on a header (removableSort) returns to that order. -->
  <DataTable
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
  </DataTable>
</template>

<style scoped>
/* The whole row opens the run, so show it as clickable. */
:deep(.run-row) {
  cursor: pointer;
}

/* Keep run IDs and start times on one line in narrow windows. */
.nowrap {
  white-space: nowrap;
}
</style>

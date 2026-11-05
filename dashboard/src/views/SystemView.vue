<script setup lang="ts">
// System page (tasks 5.11.2 and 5.11.3): every range, with its status, containers, profile and run,
// and why any of them needs attention, under two small panels for the AI planner and the saved
// scenarios. Selecting a range shows its details in a panel under the table. Nothing on this page
// can change anything.
//
// Everything comes from the system store, which loads it from the API, or from the mock fixtures in
// mock mode. While the ranges load, if loading fails, or if there are none, the page shows a loading,
// error or empty state instead, and each small panel has its own. They refresh only when the page
// opens or the operator clicks Refresh, because listing ranges runs several Docker commands for each.
import { computed, nextTick, onMounted, ref } from 'vue'
import { storeToRefs } from 'pinia'
import Column from 'primevue/column'
import DataTable, { type DataTableRowSelectEvent, type DataTableRowUnselectEvent } from 'primevue/datatable'
import ProgressSpinner from 'primevue/progressspinner'

import type { RangeSummary } from '@/api/types'
import AiPlannerPanel from '@/components/AiPlannerPanel.vue'
import ErrorMessage from '@/components/ErrorMessage.vue'
import RangeDetailPanel from '@/components/RangeDetailPanel.vue'
import RangeStatusBadge from '@/components/RangeStatusBadge.vue'
import RefreshControl from '@/components/RefreshControl.vue'
import ScenarioCountsPanel from '@/components/ScenarioCountsPanel.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import { useSystemStore } from '@/stores/system'
import { EMPTY } from '@/utils/format'
import { isTextSelected } from '@/utils/selection'

const store = useSystemStore()
// storeToRefs keeps the state reactive when it is pulled out of the store.
const {
  ranges,
  loading,
  error,
  checkedAt,
  selectedId,
  selected,
  selectedLoading,
  selectedError,
  selectedNotFound,
  ollamaStatus,
  ollamaLoading,
  ollamaError,
  ollamaUnreachable,
  approvalCounts,
  approvalCountsLoading,
  approvalCountsError,
} = storeToRefs(store)

const detailPanel = ref<InstanceType<typeof RangeDetailPanel> | null>(null)

// The table's highlighted row.
const selectedRow = computed(() => ranges.value.find((entry) => entry.range_id === selectedId.value) ?? null)

// Load everything each time the page opens.
onMounted(() => store.refresh())

/** Whether this click was the end of dragging across text. Enter and Space select a row too. */
function isDragAcrossText(event: DataTableRowSelectEvent<RangeSummary> | DataTableRowUnselectEvent) {
  return event.originalEvent.type === 'click' && isTextSelected()
}

/** Show the clicked range's details. */
function selectRange(event: DataTableRowSelectEvent<RangeSummary>) {
  if (isDragAcrossText(event)) return
  store.selectRange(event.data.range_id)
  // The panel is under the table, so in a narrow window or a long list it can start off screen,
  // and the click would seem to do nothing.
  nextTick(() => detailPanel.value?.$el.scrollIntoView({ block: 'nearest' }))
}

/** Close the details of the row that was clicked again. */
function unselectRange(event: DataTableRowUnselectEvent) {
  if (!isDragAcrossText(event)) store.clearSelection()
}
</script>

<template>
  <div class="title-row">
    <h1>System</h1>
    <RefreshControl :checked-at="checkedAt" :loading="loading" @refresh="store.refresh()" />
  </div>

  <!-- Each loads on its own, so a slow or failed one doesn't hold up the rest of the page. -->
  <div class="status-panels">
    <AiPlannerPanel
      :status="ollamaStatus"
      :loading="ollamaLoading"
      :error="ollamaError"
      :unreachable="ollamaUnreachable"
      @retry="store.fetchOllamaStatus()"
    />
    <ScenarioCountsPanel
      :counts="approvalCounts"
      :loading="approvalCountsLoading"
      :error="approvalCountsError"
      @retry="store.fetchApprovalCounts()"
    />
  </div>

  <h2 class="ranges-heading">Ranges</h2>
  <p class="intro">
    Every range (isolated target environment) and the run it belongs to. Ranges that may have been
    left behind come first.
  </p>

  <!-- Error: the last load failed, and the store has cleared the ranges, so there is no table. The
       menu and Refresh stay usable. Try again reloads; the message stays until the request finishes. -->
  <ErrorMessage v-if="error" :message="error" :loading="loading" @retry="store.fetchRanges()" />

  <!-- Loading: only while there is nothing to show yet. When ranges are already on screen, a
       refresh keeps them in place until the new list arrives, so the table doesn't flash. -->
  <div v-else-if="loading && ranges.length === 0" class="loading">
    <ProgressSpinner stroke-width="4" aria-label="Loading ranges" class="spinner" />
  </div>

  <template v-else>
    <!-- Rows keep the API's order (flagged first) until a column header is clicked. A third click
         on a header (removableSort) returns to that order. Selecting a selected row closes its
         details. -->
    <DataTable
      :value="ranges"
      data-key="range_id"
      removable-sort
      selection-mode="single"
      :selection="selectedRow"
      @row-select="selectRange"
      @row-unselect="unselectRange"
    >
      <Column field="range_id" header="Range" sortable>
        <template #body="{ data }: { data: RangeSummary }">
          <span class="nowrap">{{ data.range_id }}</span>
        </template>
      </Column>
      <Column field="status" header="Status" sortable>
        <template #body="{ data }: { data: RangeSummary }">
          <RangeStatusBadge :status="data.status" />
        </template>
      </Column>
      <Column field="container_count" header="Containers" sortable />
      <Column field="profile" header="Profile" sortable />
      <Column field="run_id" header="Run" sortable>
        <template #body="{ data }: { data: RangeSummary }">
          <div v-if="data.run_id && data.run_status" class="run">
            <RouterLink :to="{ name: 'run-detail', params: { runId: data.run_id } }" class="nowrap">
              {{ data.run_id }}
            </RouterLink>
            <StatusBadge :status="data.run_status" />
          </div>
          <template v-else>{{ EMPTY }}</template>
        </template>
      </Column>
      <!-- Spelled out rather than on hover, and given room so it doesn't wrap into a narrow column. -->
      <Column header="Attention" class="attention">
        <template #body="{ data }: { data: RangeSummary }">
          <div v-if="data.flag" class="flag">
            <span class="pi pi-exclamation-triangle flag-icon" aria-hidden="true" />
            <span>{{ data.flag }}</span>
          </div>
          <template v-else>{{ EMPTY }}</template>
        </template>
      </Column>

      <!-- Empty: loaded without error, but there are no ranges. -->
      <template #empty>No ranges right now. A range appears here once it's created.</template>
    </DataTable>

    <RangeDetailPanel
      v-if="selectedId"
      ref="detailPanel"
      :range-id="selectedId"
      :range="selected"
      :loading="selectedLoading"
      :error="selectedError"
      :not-found="selectedNotFound"
      @retry="store.fetchSelected()"
    />
  </template>
</template>

<style scoped>
/* Title on the left, the check time and Refresh on the right (wrapping below in narrow windows). */
.title-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 0.5rem 1rem;
}

/* Side by side, stacking in narrow windows. */
.status-panels {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(16rem, 1fr));
  gap: 1rem;
  margin-top: 0.5rem;
}

.ranges-heading {
  margin: 1.5rem 0 0;
  font-size: 1.25rem;
}

.intro {
  max-width: 48rem;
  margin-top: 0.5rem;
  color: var(--p-text-muted-color);
}

/* Keep IDs on one line in narrow windows. */
.nowrap {
  white-space: nowrap;
}

.run {
  display: flex;
  align-items: center;
  gap: 0.5rem;
}

:deep(.attention) {
  min-width: 14rem;
}

.flag {
  display: flex;
  gap: 0.5rem;
}

/* Orange like the warning badges: a darker shade on white, a lighter one in dark mode. */
.flag-icon {
  margin-top: 0.2rem;
  color: var(--p-orange-600);
}

@media (prefers-color-scheme: dark) {
  .flag-icon {
    color: var(--p-orange-400);
  }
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

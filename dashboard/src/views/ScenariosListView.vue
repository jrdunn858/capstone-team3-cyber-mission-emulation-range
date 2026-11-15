<script setup lang="ts">
// Scenarios page (task 5.5.6): every saved scenario, oldest first, with its name, ID, target
// template, approval status and number of runs. Clicking one opens its page. The filter shows one
// approval status; it's kept in the URL (?approval_status=...), so the System page's counts link
// straight to a filtered list.
//
// The scenarios come from the scenarios store, which loads them from the API (5.5.5), or from the
// mock fixtures in mock mode. While they load, if loading fails, or if there are none, the page
// shows a loading, error or empty state instead.
import { computed, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { storeToRefs } from 'pinia'
import Column from 'primevue/column'
import DataTable, { type DataTableRowClickEvent } from 'primevue/datatable'
import ProgressSpinner from 'primevue/progressspinner'
import SelectButton from 'primevue/selectbutton'

import type { ApprovalStatus, ScenarioSummary } from '@/api/types'
import ApprovalBadge from '@/components/ApprovalBadge.vue'
import ErrorMessage from '@/components/ErrorMessage.vue'
import RefreshControl from '@/components/RefreshControl.vue'
import { useScenariosStore } from '@/stores/scenarios'
import { isTextSelected } from '@/utils/selection'

const store = useScenariosStore()
// storeToRefs keeps the state reactive when it is pulled out of the store.
const { scenarios, loading, error, checkedAt } = storeToRefs(store)
const route = useRoute()
const router = useRouter()

type Filter = ApprovalStatus | 'all'

/** The filter's choices, in the System page's wording. */
const FILTERS: { label: string; value: Filter }[] = [
  { label: 'All', value: 'all' },
  { label: 'Approved', value: 'approved' },
  { label: 'Waiting for approval', value: 'pending_approval' },
  { label: 'Rejected', value: 'rejected' },
]

/** The approval status in the URL, or null for every scenario (also for a status that doesn't exist). */
const approvalStatus = computed<ApprovalStatus | null>(() => {
  const value = route.query.approval_status
  const filter = FILTERS.find((choice) => choice.value !== 'all' && choice.value === value)
  return filter ? (filter.value as ApprovalStatus) : null
})

/** The filter's label for the current status, in lower case for the empty-list message. */
const filterLabel = computed(() => FILTERS.find((choice) => choice.value === approvalStatus.value)?.label.toLowerCase())

/** Show another status by changing the URL, so a reload or a shared link keeps the filter. */
function setFilter(value: Filter) {
  router.replace({ query: value === 'all' ? {} : { approval_status: value } })
}

// Load when the page opens and whenever the filter in the URL changes.
watch(approvalStatus, (status) => store.fetchScenarios(status), { immediate: true })

/** Open the clicked scenario's page. */
function openScenario(event: DataTableRowClickEvent<ScenarioSummary>) {
  // A click on the name link is handled by the link itself, which also lets Ctrl+click open the
  // scenario in a new tab, so don't navigate a second time here.
  if ((event.originalEvent.target as HTMLElement).closest('a')) return
  if (isTextSelected()) return
  router.push({ name: 'scenario-detail', params: { scenarioId: event.data.scenario_id } })
}
</script>

<template>
  <div class="title-row">
    <h1>Scenarios</h1>
    <RefreshControl :checked-at="checkedAt" :loading="loading" @refresh="store.fetchScenarios(approvalStatus)" />
  </div>

  <SelectButton
    :model-value="approvalStatus ?? 'all'"
    :options="FILTERS"
    option-label="label"
    option-value="value"
    :allow-empty="false"
    aria-label="Show scenarios by approval status"
    class="filter"
    @update:model-value="setFilter"
  />

  <!-- Error: the last load failed, and the store has cleared the list, so there is no table. -->
  <ErrorMessage v-if="error" :message="error" :loading="loading" @retry="store.fetchScenarios(approvalStatus)" />

  <!-- Loading: only while there is nothing to show yet, so a refresh doesn't flash the table. -->
  <div v-else-if="loading && scenarios.length === 0" class="loading">
    <ProgressSpinner stroke-width="4" aria-label="Loading scenarios" class="spinner" />
  </div>

  <!-- Rows keep the API's oldest-first order until a column header is clicked. -->
  <DataTable
    v-else
    :value="scenarios"
    data-key="scenario_id"
    removable-sort
    row-hover
    :row-class="() => 'scenario-row'"
    @row-click="openScenario"
  >
    <Column field="scenario_name" header="Name" sortable>
      <template #body="{ data }: { data: ScenarioSummary }">
        <RouterLink :to="{ name: 'scenario-detail', params: { scenarioId: data.scenario_id } }">
          {{ data.scenario_name }}
        </RouterLink>
      </template>
    </Column>
    <Column field="scenario_id" header="ID" sortable>
      <template #body="{ data }: { data: ScenarioSummary }">
        <span class="nowrap">{{ data.scenario_id }}</span>
      </template>
    </Column>
    <Column field="target_template" header="Target template" sortable />
    <Column field="approval_status" header="Approval" sortable>
      <template #body="{ data }: { data: ScenarioSummary }">
        <ApprovalBadge :status="data.approval_status" />
      </template>
    </Column>
    <Column field="run_count" header="Runs" sortable />

    <!-- Empty: loaded without error, but nothing to list. -->
    <template #empty>
      <template v-if="approvalStatus">
        No scenarios are {{ filterLabel }}.
        <RouterLink :to="{ name: 'scenarios' }">Show all scenarios</RouterLink>
      </template>
      <template v-else>
        No saved scenarios yet.
        <RouterLink :to="{ name: 'scenario-new' }">Write a new scenario</RouterLink>
      </template>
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

.filter {
  margin-bottom: 1rem;
}

/* The whole row opens the scenario, so show it as clickable. */
:deep(.scenario-row) {
  cursor: pointer;
}

/* Keep scenario IDs on one line in narrow windows. */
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

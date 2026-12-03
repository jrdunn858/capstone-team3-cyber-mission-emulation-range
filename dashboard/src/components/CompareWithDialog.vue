<script setup lang="ts">
// Compare with… on a run's page (5.8.2): choose other runs of the same scenario, and the comparison
// page (5.8.1) opens with this run and those. The other runs load when the dialog opens: the newest
// OTHER_RUNS_SHOWN of them, each with its status, target template, settings and start time, so the
// ones run on another target type or with other settings can be told apart. Up to MAX_SETTINGS runs
// are compared at a time, this one included.
//
// Usage: <CompareWithDialog v-model:visible="shown" :run="run" />
import { computed, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { storeToRefs } from 'pinia'
import Button from 'primevue/button'
import Checkbox from 'primevue/checkbox'
import Dialog from 'primevue/dialog'
import Message from 'primevue/message'
import ProgressSpinner from 'primevue/progressspinner'

import type { RunDetail } from '@/api/types'
import StatusBadge from '@/components/StatusBadge.vue'
import { useRunCompareStore } from '@/stores/runCompare'
import { formatDateTime } from '@/utils/format'
import { MAX_SETTINGS, describeRun } from '@/utils/runSettings'

const visible = defineModel<boolean>('visible', { required: true })

const props = defineProps<{
  /** The run whose page this is: always one of the runs compared. */
  run: RunDetail
}>()

const store = useRunCompareStore()
const { otherRuns, otherRunsLoading, otherRunsError } = storeToRefs(store)
const router = useRouter()

/** The IDs of the other runs chosen, in the order they were chosen. */
const chosen = ref<string[]>([])

/** How many other runs can be chosen. */
const room = MAX_SETTINGS - 1

// Each time the dialog opens, the scenario's other runs are loaded again and nothing is chosen.
watch(
  visible,
  (shown) => {
    if (!shown) return
    chosen.value = []
    store.fetchOtherRuns(props.run.scenario_id, props.run.run_id)
  },
  { immediate: true },
)

const full = computed(() => chosen.value.length >= room)

async function compare() {
  if (chosen.value.length === 0) return
  const runs = [props.run.run_id, ...chosen.value].join(',')
  visible.value = false
  await router.push({ name: 'run-compare', query: { runs } })
}
</script>

<template>
  <Dialog
    v-model:visible="visible"
    modal
    header="Compare with other runs"
    :style="{ width: '36rem', maxWidth: 'calc(100vw - 2rem)' }"
  >
    <p class="intro">
      Choose up to {{ room }} other runs of <strong>{{ run.scenario_name }}</strong> to see side by side with this one.
      This run is {{ describeRun(run) }}.
    </p>

    <div v-if="otherRunsLoading" class="loading">
      <ProgressSpinner stroke-width="4" aria-label="Loading the scenario's other runs" class="spinner" />
    </div>
    <Message v-else-if="otherRunsError" severity="error" icon="pi pi-exclamation-triangle">
      {{ otherRunsError }}
    </Message>
    <p v-else-if="otherRuns.length === 0" class="none">
      This scenario has no other runs yet. Run it again from
      <RouterLink :to="{ name: 'scenario-detail', params: { scenarioId: run.scenario_id } }" @click="visible = false">
        its page</RouterLink
      >, where Run with… runs it with other settings.
    </p>
    <ul v-else class="runs">
      <li v-for="other in otherRuns" :key="other.run_id" class="run">
        <Checkbox
          v-model="chosen"
          :value="other.run_id"
          :input-id="`compare-${other.run_id}`"
          :disabled="full && !chosen.includes(other.run_id)"
        />
        <label :for="`compare-${other.run_id}`" class="run-label">
          <span class="run-id">{{ other.run_id }}</span>
          <span class="details">
            <StatusBadge :status="other.status" />
            <span>{{ describeRun(other) }}</span>
            <span class="muted">{{ formatDateTime(other.started_at) }}</span>
          </span>
        </label>
      </li>
    </ul>

    <template #footer>
      <Button label="Cancel" severity="secondary" text @click="visible = false" />
      <Button label="Compare" icon="pi pi-arrow-right-arrow-left" :disabled="chosen.length === 0" @click="compare" />
    </template>
  </Dialog>
</template>

<style scoped>
.intro {
  margin-top: 0;
}

.runs {
  margin: 0;
  padding: 0;
  list-style: none;
}

.run {
  display: flex;
  align-items: flex-start;
  gap: 0.75rem;
  padding: 0.625rem 0;
  border-bottom: 1px solid var(--p-content-border-color);
}

.run-label {
  display: flex;
  flex-direction: column;
  gap: 0.25rem;
  min-width: 0;
  cursor: pointer;
}

.run-id {
  font-weight: 600;
  overflow-wrap: anywhere;
}

.details {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.25rem 0.75rem;
  font-size: 0.875rem;
}

.muted {
  color: var(--p-text-muted-color);
}

.loading {
  display: flex;
  justify-content: center;
  padding: 1.5rem 0;
}

.spinner {
  width: 2rem;
  height: 2rem;
}
</style>

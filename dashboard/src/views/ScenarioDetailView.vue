<script setup lang="ts">
// A saved scenario's page (task 5.5.6): its approval status and decision, target template,
// vulnerability, environment settings and test cases, with Review while it waits for approval and
// Run once it's approved. Review opens the scenario's review page, where it's approved or rejected
// (5.5.3). Run starts a run of the scenario and opens the new run's page (5.5.4).
//
// The scenario comes from the scenario detail store, which loads it from the API (5.5.5), or from
// the mock fixtures in mock mode. While it loads, if loading fails, or if no saved scenario has this
// ID, the page shows a loading, error or "not found" state instead. Its fields and test cases are
// shown by ScenarioContents, as on the review page.
import { watch } from 'vue'
import { useRouter } from 'vue-router'
import { storeToRefs } from 'pinia'
import Button from 'primevue/button'
import Message from 'primevue/message'
import ProgressSpinner from 'primevue/progressspinner'

import ApprovalBadge from '@/components/ApprovalBadge.vue'
import ErrorMessage from '@/components/ErrorMessage.vue'
import RefreshControl from '@/components/RefreshControl.vue'
import ScenarioContents from '@/components/ScenarioContents.vue'
import { useScenarioDetailStore } from '@/stores/scenarioDetail'

// The scenario ID from the URL (/scenarios/:scenarioId), passed in by the router.
const props = defineProps<{ scenarioId: string }>()

const store = useScenarioDetailStore()
// storeToRefs keeps the state reactive when it is pulled out of the store.
const { detail, loading, error, notFound, checkedAt, starting, startError } = storeToRefs(store)
const router = useRouter()

// Load when the page opens and whenever the scenario ID in the URL changes, since Vue reuses this
// page when going from one scenario straight to another.
watch(() => props.scenarioId, (scenarioId) => store.fetchScenario(scenarioId), { immediate: true })

/**
 * Start a run of this scenario and open the new run's page, where it can be followed and killed
 * (5.5.4). If it can't be started, the page shows why and no run is opened.
 */
async function run() {
  const scenarioId = props.scenarioId
  const runId = await store.startRun(scenarioId)
  // Open the new run, unless the operator has gone to another page in the meantime.
  const here = router.currentRoute.value
  if (runId && here.name === 'scenario-detail' && here.params.scenarioId === scenarioId) {
    await router.push({ name: 'run-detail', params: { runId } })
  }
}
</script>

<template>
  <RouterLink :to="{ name: 'scenarios' }" class="back-link">
    <span class="pi pi-arrow-left" aria-hidden="true" /> All scenarios
  </RouterLink>

  <!-- Not found: the API says no saved scenario has this ID. -->
  <template v-if="notFound">
    <h1>Scenario not found</h1>
    <p>There is no saved scenario with the ID <strong>{{ scenarioId }}</strong>.</p>
  </template>

  <!-- Error: the scenario couldn't be loaded. Try again reloads it. -->
  <template v-else-if="error">
    <h1>Scenario {{ scenarioId }}</h1>
    <ErrorMessage :message="error" :loading="loading" @retry="store.fetchScenario(scenarioId)" />
  </template>

  <!-- Loading: the scenario hasn't arrived yet. A refresh keeps it on screen instead. -->
  <div v-else-if="!detail" class="loading">
    <ProgressSpinner stroke-width="4" aria-label="Loading scenario" class="spinner" />
  </div>

  <template v-else>
    <!-- Title row: name and approval status, with Refresh and what the status allows at the right end. -->
    <div class="title-row">
      <h1>{{ detail.scenario.scenario_name }}</h1>
      <ApprovalBadge :status="detail.approval.approval_status" />
      <div class="actions">
        <RefreshControl :checked-at="checkedAt" :loading="loading" @refresh="store.fetchScenario(scenarioId)" />
        <!-- An AI draft waiting for approval is reviewed on its review page (5.5.3). -->
        <RouterLink
          v-if="detail.approval.approval_status === 'pending_approval'"
          v-slot="{ navigate }"
          :to="{ name: 'scenario-review', params: { scenarioId } }"
          custom
        >
          <Button label="Review" icon="pi pi-check-square" @click="navigate" />
        </RouterLink>
        <!-- An approved scenario can be run (5.5.4). The button is busy until the new run is
             created, so a second click can't start a second run. -->
        <Button
          v-else-if="detail.approval.approval_status === 'approved'"
          label="Run"
          icon="pi pi-play"
          :loading="starting"
          @click="run"
        />
      </div>
    </div>

    <!-- Why the run couldn't be started, in the API's words. -->
    <Message v-if="startError" severity="error" icon="pi pi-exclamation-triangle" class="start-error">
      The run wasn't started. {{ startError }}
    </Message>

    <ScenarioContents :detail="detail" />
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

/* Push Refresh and the Review or Run button to the right end of the title row. */
.actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.5rem 0.75rem;
  margin-left: auto;
}

/* A little room under the title row; the fields below bring their own. */
.start-error {
  margin-top: 0.5rem;
  overflow-wrap: anywhere;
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

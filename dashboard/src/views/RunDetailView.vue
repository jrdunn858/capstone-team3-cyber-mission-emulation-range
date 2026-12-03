<script setup lang="ts">
// Run detail page (task 5.3.4): the header for one run, with its status, scenario, target
// template, start and end time, and duration, followed by why it ended as error if it did
// (5.14.1), its kill record if an operator killed it (5.4.3), its measurements (5.3.6), test case
// results (5.3.5) and event log (5.3.7). The kill switch (5.4.2) is in the title row, with Compare
// with…, which opens the run side by side with other runs of its scenario (5.8.2, 5.8.1).
//
// The run and its events come from the run detail store (5.3.3), which loads them from the API,
// or from the mock fixtures in mock mode. While the run loads, if loading fails, or if no run has
// this ID, the page shows a loading, error or "not found" state instead. The events load
// separately, so the event log has its own loading and error states. Nothing updates by itself yet,
// so the title row has a Refresh button, and a run that hasn't ended says to use it.
import { computed, ref, watch } from 'vue'
import { storeToRefs } from 'pinia'
import Button from 'primevue/button'
import Message from 'primevue/message'
import ProgressSpinner from 'primevue/progressspinner'

import CompareWithDialog from '@/components/CompareWithDialog.vue'
import ErrorMessage from '@/components/ErrorMessage.vue'
import EventLogPanel from '@/components/EventLogPanel.vue'
import KillRecordPanel from '@/components/KillRecordPanel.vue'
import KillSwitchButton from '@/components/KillSwitchButton.vue'
import RefreshControl from '@/components/RefreshControl.vue'
import RunErrorPanel from '@/components/RunErrorPanel.vue'
import RunMetricsPanel from '@/components/RunMetricsPanel.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import TestCaseResultsTable from '@/components/TestCaseResultsTable.vue'
import { useRunDetailStore } from '@/stores/runDetail'
import { formatDateTime, formatDuration, formatUtc } from '@/utils/format'

// The run ID from the URL (/runs/:runId), passed in by the router.
const props = defineProps<{ runId: string }>()

const store = useRunDetailStore()
// storeToRefs keeps the state reactive when it is pulled out of the store.
const { run, loading, error, notFound, checkedAt, events, eventsLoading, eventsError } = storeToRefs(store)

// The run's environment settings as [name, value] pairs, in the order the API sends them.
const settings = computed(() => Object.entries(run.value?.environment_config ?? {}))

/**
 * The run hasn't ended, and no kill is in progress: what's on the page is as of the last load, so the
 * page says to refresh. While a kill is in progress the kill record panel says so instead.
 */
const notEnded = computed(() => {
  const active = run.value?.status === 'pending' || run.value?.status === 'running'
  return active && run.value?.killed_at === null
})

/** True while Compare with…'s dialog is open (5.8.2). */
const comparing = ref(false)

/**
 * Load the run and its events at the same time. fetchRun goes first because, when the run ID
 * has changed, it clears the previous run's events before the new ones are requested.
 */
function load(runId: string) {
  store.fetchRun(runId)
  store.fetchEvents(runId)
}

// Load when the page opens and whenever the run ID in the URL changes. Vue reuses this page
// when going from one run straight to another, so loading only when the page opens would keep
// showing the first run. Durations of running runs are as of this load.
watch(() => props.runId, load, { immediate: true })
</script>

<template>
  <RouterLink :to="{ name: 'runs' }" class="back-link">
    <span class="pi pi-arrow-left" aria-hidden="true" /> All runs
  </RouterLink>

  <!-- Not found: the API says no run has this ID. -->
  <template v-if="notFound">
    <h1>Run not found</h1>
    <p>There is no run with the ID <strong>{{ runId }}</strong>.</p>
  </template>

  <!-- Error: the run couldn't be loaded. Try again reloads the run and its events; the message
       stays until the new request finishes. -->
  <template v-else-if="error">
    <h1>Run {{ runId }}</h1>
    <ErrorMessage :message="error" :loading="loading" @retry="load(runId)" />
  </template>

  <!-- Loading: the run hasn't arrived yet. A refresh of the same run keeps it on screen instead. -->
  <div v-else-if="!run" class="loading">
    <ProgressSpinner stroke-width="4" aria-label="Loading run" class="spinner" />
  </div>

  <template v-else>
    <!-- Title row: run ID and status, with Refresh at the right end, and the kill switch beside it
         while the run is active. -->
    <div class="title-row">
      <h1>Run {{ run.run_id }}</h1>
      <StatusBadge :status="run.status" />
      <div class="actions">
        <RefreshControl :checked-at="checkedAt" :loading="loading || eventsLoading" @refresh="load(runId)" />
        <!-- Other runs of this scenario side by side with this one (5.8.2, 5.8.1). -->
        <Button
          label="Compare with…"
          icon="pi pi-arrow-right-arrow-left"
          severity="secondary"
          @click="comparing = true"
        />
        <KillSwitchButton :run="run" />
      </div>
    </div>
    <CompareWithDialog v-model:visible="comparing" :run="run" />

    <!-- The page doesn't update by itself yet, so a new run would look stuck at Pending. The
         comparison page says the same about its runs. -->
    <Message v-if="notEnded" severity="info" icon="pi pi-info-circle" class="not-ended">
      This run hasn't ended yet. Refresh to see results as they come in.
    </Message>

    <!-- A run that hasn't started or ended yet shows "—" for those times. Times are in the
         viewer's local time, with the exact UTC time on hover. -->
    <dl class="run-fields">
      <div>
        <dt>Scenario</dt>
        <dd>
          {{ run.scenario_name }}
          <span class="scenario-id">{{ run.scenario_id }}</span>
        </dd>
      </div>
      <div>
        <dt>Target template</dt>
        <dd>{{ run.target_template }}</dd>
      </div>
      <div>
        <dt>Started</dt>
        <dd :title="formatUtc(run.started_at)">{{ formatDateTime(run.started_at) }}</dd>
      </div>
      <div>
        <dt>Ended</dt>
        <dd :title="formatUtc(run.ended_at)">{{ formatDateTime(run.ended_at) }}</dd>
      </div>
      <div>
        <dt>Duration</dt>
        <dd>{{ formatDuration(run.duration_seconds) }}</dd>
      </div>
      <!-- Only profile, replicas and tool_image change the environment so far: profile and replicas hold
           the values used for the run's environment (4.5.1), and tool_image is the image its tool
           container was started from (2.6.2). The others are recorded but not applied, so a run's
           results can't be put down to them. Change the note when they are. -->
      <div class="settings-field">
        <dt>
          Environment settings
          <span class="note">(only profile, replicas and tool_image change a run; any others are notes)</span>
        </dt>
        <dd>
          <ul v-if="settings.length > 0" class="settings">
            <li v-for="[name, value] in settings" :key="name">{{ name }} = {{ value }}</li>
          </ul>
          <template v-else>None</template>
        </dd>
      </div>
    </dl>

    <!-- Why the run couldn't be carried out; only on a run that ended as error. -->
    <RunErrorPanel :run="run" />
    <!-- Who killed the run, when and why; only on a run that was killed or is being killed. -->
    <KillRecordPanel :run="run" />
    <!-- Near the top, so a failed cleanup is visible without scrolling. -->
    <RunMetricsPanel :run="run" />
    <TestCaseResultsTable :test-cases="run.test_cases" />
    <EventLogPanel
      :events="events"
      :loading="eventsLoading"
      :error="eventsError"
      @retry="store.fetchEvents(runId)"
    />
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

/* Push Refresh and the kill switch to the right end of the title row. */
.actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.5rem 0.75rem;
  margin-left: auto;
}

.not-ended {
  margin-top: 0.75rem;
}

/* Fields side by side, wrapping onto more rows in narrow windows. Styled like the runs table. */
.run-fields {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(11rem, 1fr));
  gap: 1rem 2rem;
  margin: 0.5rem 0 0;
  padding: 1rem 1.25rem;
  background: var(--p-content-background);
  border: 1px solid var(--p-content-border-color);
  border-radius: var(--p-content-border-radius);
}

.run-fields dt {
  font-size: 0.875rem;
  color: var(--p-text-muted-color);
  margin-bottom: 0.25rem;
}

.run-fields dd {
  margin: 0;
}

.scenario-id {
  display: block;
  font-size: 0.875rem;
  color: var(--p-text-muted-color);
  overflow-wrap: anywhere;
}

/* Settings can be long, so they get a row of their own. */
.settings-field {
  grid-column: 1 / -1;
}

.note {
  font-size: 0.8125rem;
}

.settings {
  margin: 0;
  padding: 0;
  list-style: none;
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

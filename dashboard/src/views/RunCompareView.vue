<script setup lang="ts">
// Comparison of runs (task 5.8.1): two or more runs of one scenario side by side. Each run is a
// column, headed by the settings it ran with, and each test case a row with every run's result. A
// row whose result isn't the same in every run is highlighted. Opening a row shows each of its steps:
// its command and, for each run, how it ended (2.6.4), so which commands work and which fail with each
// set of settings is plain to see.
//
// The runs are named in the URL (/runs/compare?runs=<id>,<id>), so a comparison can be reloaded or
// shared. They come from Run with… on a scenario's page (5.8.4), which opens this page with the runs
// it started, or Compare with… on a run's page (5.8.2). Nothing updates by itself, so the title row
// has a Refresh button, as a run's page does.
import { computed, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { storeToRefs } from 'pinia'
import Checkbox from 'primevue/checkbox'
import Column from 'primevue/column'
import DataTable from 'primevue/datatable'
import Message from 'primevue/message'
import ProgressSpinner from 'primevue/progressspinner'
import Tag from 'primevue/tag'

import type { RunDetail, StepResult, TestCaseResult } from '@/api/types'
import RefreshControl from '@/components/RefreshControl.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import { useRunCompareStore } from '@/stores/runCompare'
import { formatDuration } from '@/utils/format'
import { resultLabel } from '@/utils/results'
import { describeRun, settingsOf } from '@/utils/runSettings'

const route = useRoute()
const store = useRunCompareStore()
const { runs, failures, loading, checkedAt } = storeToRefs(store)

/** The run IDs in the URL, in order, each once. */
const runIds = computed(() => {
  const named = route.query.runs
  const text = Array.isArray(named) ? named.join(',') : (named ?? '')
  const ids = text
    .split(',')
    .map((id) => id.trim())
    .filter((id) => id !== '')
  return [...new Set(ids)]
})

// Load when the page opens and whenever the runs in the URL change.
watch(
  runIds,
  (ids) => {
    if (ids.length > 1) store.fetchRuns(ids)
  },
  { immediate: true },
)

/** The runs that loaded, in the URL's order. */
const shown = computed<RunDetail[]>(() => runIds.value.flatMap((id) => (runs.value[id] ? [runs.value[id]] : [])))

/** The scenarios the runs are of; one, unless runs of different scenarios were named. */
const scenarioIds = computed(() => [...new Set(shown.value.map((run) => run.scenario_id))])

/** How many of the runs haven't ended yet. */
const active = computed(() => shown.value.filter((run) => run.status === 'pending' || run.status === 'running').length)

// What's shown for each run: its target template, which runs of one scenario can differ in (1.8), and
// the settings that change its environment.
const SETTINGS: readonly [name: string, label: string][] = [
  ['target_template', 'Target template'],
  ['profile', 'Profile'],
  ['replicas', 'Targets'],
  ['tool_image', 'Tool image'],
]

/**
 * A run's target template, or one of its settings: its profile and replicas as its environment had
 * them (baseline and 1 when its record has none, as in older sample data), or "none" for a tool image
 * it didn't have. So a card says the same as its column's heading.
 */
function settingValue(run: RunDetail, name: string): string {
  if (name === 'target_template') return run.target_template
  const own = settingsOf(run.environment_config)
  if (name === 'profile') return run.environment_config.profile ?? own.profile
  if (name === 'replicas') return run.environment_config.replicas ?? String(own.replicas)
  return run.environment_config[name] ?? 'none'
}

/** The settings whose value isn't the same in every run: what tells the runs apart. */
const differingSettings = computed(
  () => new Set(SETTINGS.map(([name]) => name).filter((name) => new Set(shown.value.map((run) => settingValue(run, name))).size > 1)),
)

/** One step's results across the runs. */
interface StepRow {
  number: number
  command: string
  runIn: 'target' | 'tool'
  byRun: Record<string, StepResult>
  differs: boolean
}

/** One test case's results across the runs. */
interface CaseRow {
  testCaseId: string
  action: string
  expectedOutcome: string
  byRun: Record<string, TestCaseResult>
  differs: boolean
  steps: StepRow[]
}

/** Whether results differ: at least two runs have one (other than pending) and they aren't all the same. */
function differ(results: (string | undefined)[]): boolean {
  const settled = results.filter((result) => result !== undefined && result !== 'pending')
  return new Set(settled).size > 1
}

/** A test case's steps across the runs, by number, from the results each run saved (2.6.4). */
function stepRows(byRun: Record<string, TestCaseResult>): StepRow[] {
  const byNumber = new Map<number, StepRow>()
  for (const run of shown.value) {
    for (const step of byRun[run.run_id]?.steps ?? []) {
      let row = byNumber.get(step.number)
      if (!row) {
        row = { number: step.number, command: step.command, runIn: step.run_in, byRun: {}, differs: false }
        byNumber.set(step.number, row)
      }
      row.byRun[run.run_id] = step
    }
  }
  return [...byNumber.values()]
    .sort((first, second) => first.number - second.number)
    .map((row) => ({ ...row, differs: differ(shown.value.map((run) => row.byRun[run.run_id]?.result)) }))
}

/** Every test case, in the order the runs have them (a scenario's test cases keep their IDs). */
const rows = computed<CaseRow[]>(() => {
  const byId = new Map<string, CaseRow>()
  for (const run of shown.value) {
    for (const testCase of run.test_cases) {
      let row = byId.get(testCase.test_case_id)
      if (!row) {
        row = {
          testCaseId: testCase.test_case_id,
          action: testCase.action,
          expectedOutcome: testCase.expected_outcome,
          byRun: {},
          differs: false,
          steps: [],
        }
        byId.set(testCase.test_case_id, row)
      }
      row.byRun[run.run_id] = testCase
    }
  }
  return [...byId.values()].map((row) => ({
    ...row,
    differs: differ(shown.value.map((run) => row.byRun[run.run_id]?.result)),
    steps: stepRows(row.byRun),
  }))
})

/** True when only the test cases whose results differ are listed. */
const onlyDiffering = ref(false)

const listedRows = computed(() => (onlyDiffering.value ? rows.value.filter((row) => row.differs) : rows.value))

/** For example "5 test cases, 2 with different results". */
const summary = computed(() => {
  const total = rows.value.length
  const differing = rows.value.filter((row) => row.differs).length
  const noun = total === 1 ? 'test case' : 'test cases'
  if (differing === 0) return `${total} ${noun}, all with the same results so far`
  return `${total} ${noun}, ${differing} with different results`
})

/** The open rows, by test case ID. */
const expandedRows = ref<Record<string, boolean>>({})

function rowClass(row: CaseRow): string | undefined {
  return row.differs ? 'differs' : undefined
}

/** Where a step runs, in words. */
function place(runIn: 'target' | 'tool'): string {
  return runIn === 'tool' ? 'In the tool container' : 'In the target'
}
</script>

<template>
  <RouterLink :to="{ name: 'runs' }" class="back-link">
    <span class="pi pi-arrow-left" aria-hidden="true" /> All runs
  </RouterLink>

  <div class="title-row">
    <h1>Compare runs</h1>
    <div v-if="runIds.length > 1" class="actions">
      <RefreshControl :checked-at="checkedAt" :loading="loading" @refresh="store.fetchRuns(runIds)" />
    </div>
  </div>

  <!-- Fewer than two runs named: nothing to compare yet. -->
  <p v-if="runIds.length < 2" class="intro">
    Choose two or more runs of one scenario to compare. On a run's page, choose
    <strong>Compare with…</strong>; or on a scenario's page, choose <strong>Run with…</strong> and run it with several
    settings.
  </p>

  <template v-else>
    <!-- A run that couldn't be loaded is left out, and says why; the others still show. -->
    <Message
      v-for="(why, runId) in failures"
      :key="runId"
      severity="error"
      icon="pi pi-exclamation-triangle"
      class="message"
    >
      {{ why }}
    </Message>

    <div v-if="shown.length === 0 && loading" class="loading">
      <ProgressSpinner stroke-width="4" aria-label="Loading runs" class="spinner" />
    </div>

    <Message v-else-if="scenarioIds.length > 1" severity="error" icon="pi pi-exclamation-triangle" class="message">
      These runs are of different scenarios ({{ scenarioIds.join(', ') }}), so their test cases can't be lined up.
      Compare runs of one scenario.
    </Message>

    <template v-else-if="shown.length > 0">
      <p class="scenario">
        {{ shown[0]!.scenario_name }}
        <RouterLink :to="{ name: 'scenario-detail', params: { scenarioId: shown[0]!.scenario_id } }" class="scenario-id">
          {{ shown[0]!.scenario_id }}
        </RouterLink>
      </p>

      <Message v-if="active > 0" severity="info" icon="pi pi-info-circle" class="message">
        {{ active === 1 ? "1 of these runs hasn't" : `${active} of these runs haven't` }} ended yet. Refresh to see
        results as they come in.
      </Message>

      <!-- One card per run: its page, how it's going, and its settings, with the ones that differ marked. -->
      <ol class="run-cards">
        <li v-for="(run, index) in shown" :key="run.run_id" class="run-card">
          <span class="run-number">Run {{ index + 1 }}</span>
          <RouterLink :to="{ name: 'run-detail', params: { runId: run.run_id } }" class="run-link">
            {{ run.run_id }}
          </RouterLink>
          <StatusBadge :status="run.status" />
          <dl class="settings">
            <div
              v-for="[name, label] in SETTINGS"
              :key="name"
              :class="{ differs: differingSettings.has(name) }"
            >
              <dt>{{ label }}</dt>
              <dd>{{ settingValue(run, name) }}</dd>
            </div>
          </dl>
        </li>
      </ol>

      <div class="table-heading">
        <h2>Test cases</h2>
        <span class="summary">{{ summary }}</span>
        <div class="only-differing">
          <Checkbox v-model="onlyDiffering" input-id="only-differing" binary />
          <label for="only-differing">Only the ones with different results</label>
        </div>
      </div>

      <!-- Open a row to see its steps. Rows stay in scenario order. -->
      <DataTable
        v-model:expanded-rows="expandedRows"
        :value="listedRows"
        data-key="testCaseId"
        :row-class="rowClass"
        class="comparison"
      >
        <Column expander class="expander" />
        <Column header="Test case">
          <template #body="{ data }: { data: CaseRow }">
            <span class="case-id">{{ data.testCaseId }}</span>
            <span class="case-action">{{ data.action }}</span>
          </template>
        </Column>
        <Column v-for="(run, index) in shown" :key="run.run_id">
          <template #header>
            <span class="column-head">
              Run {{ index + 1 }}
              <small>{{ describeRun(run) }}</small>
            </span>
          </template>
          <template #body="{ data }: { data: CaseRow }">
            <span v-if="data.byRun[run.run_id]" class="cell">
              <Tag
                :value="resultLabel(data.byRun[run.run_id]!.result).label"
                :severity="resultLabel(data.byRun[run.run_id]!.result).severity"
              />
              <span class="duration">{{ formatDuration(data.byRun[run.run_id]!.duration_seconds) }}</span>
            </span>
            <span v-else class="muted">Not in this run</span>
          </template>
        </Column>

        <template #expansion="{ data }: { data: CaseRow }">
          <div class="steps">
            <p class="expected"><span class="muted">Expected:</span> {{ data.expectedOutcome }}</p>

            <!-- Each step, and how it ended in each run (2.6.4). -->
            <section
              v-for="step in data.steps"
              :key="step.number"
              class="step"
              :class="{ differs: step.differs }"
            >
              <h3>
                Step {{ step.number }} <span class="muted">· {{ place(step.runIn) }}</span>
              </h3>
              <code class="command">{{ step.command }}</code>
              <ul class="step-results">
                <li v-for="(run, index) in shown" :key="run.run_id" class="step-result">
                  <span class="step-run">Run {{ index + 1 }}</span>
                  <template v-if="step.byRun[run.run_id]">
                    <Tag
                      :value="resultLabel(step.byRun[run.run_id]!.result).label"
                      :severity="resultLabel(step.byRun[run.run_id]!.result).severity"
                    />
                    <span v-if="step.byRun[run.run_id]!.exit_code !== null" class="exit">
                      exit {{ step.byRun[run.run_id]!.exit_code }}
                    </span>
                    <span v-if="step.byRun[run.run_id]!.summary" class="step-summary">
                      {{ step.byRun[run.run_id]!.summary }}
                    </span>
                    <pre v-if="step.byRun[run.run_id]!.output" class="output">{{ step.byRun[run.run_id]!.output }}</pre>
                    <pre v-if="step.byRun[run.run_id]!.errors" class="output errors">{{ step.byRun[run.run_id]!.errors }}</pre>
                  </template>
                  <span v-else class="muted">No result for this step</span>
                </li>
              </ul>
            </section>

            <!-- Runs from before each step's result was saved, or a test case not run yet: what was observed. -->
            <template v-if="data.steps.length === 0">
              <p class="muted">No step results to compare. What each run observed:</p>
              <ul class="step-results">
                <li v-for="(run, index) in shown" :key="run.run_id" class="step-result">
                  <span class="step-run">Run {{ index + 1 }}</span>
                  <pre class="output">{{ data.byRun[run.run_id]?.actual_outcome ?? 'Nothing yet.' }}</pre>
                </li>
              </ul>
            </template>
          </div>
        </template>

        <template #empty>No test cases with different results.</template>
      </DataTable>
    </template>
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

.actions {
  margin-left: auto;
}

.intro {
  max-width: 42rem;
}

.message {
  margin-top: 0.75rem;
}

.scenario {
  margin: 0.25rem 0 0;
  font-size: 1.125rem;
}

.scenario-id {
  margin-left: 0.5rem;
  font-size: 0.875rem;
  overflow-wrap: anywhere;
}

/* The runs side by side, wrapping onto more rows in narrow windows. */
/* Wide enough that a target template such as linux-basic stays on one line beside its label. */
.run-cards {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(16rem, 1fr));
  gap: 0.75rem;
  margin: 1rem 0 0;
  padding: 0;
  list-style: none;
}

.run-card {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 0.375rem;
  padding: 0.75rem 1rem;
  background: var(--p-content-background);
  border: 1px solid var(--p-content-border-color);
  border-radius: var(--p-content-border-radius);
}

.run-number {
  font-weight: 600;
}

.run-link {
  overflow-wrap: anywhere;
}

.settings {
  display: grid;
  grid-template-columns: auto 1fr;
  gap: 0.125rem 0.75rem;
  margin: 0.25rem 0 0;
}

.settings div {
  display: contents;
}

.settings dt {
  color: var(--p-text-muted-color);
}

.settings dd {
  margin: 0;
  overflow-wrap: anywhere;
}

/* A setting that isn't the same in every run: what the comparison is about. */
.settings .differs dt,
.settings .differs dd {
  font-weight: 600;
  color: var(--p-primary-color);
}

.table-heading {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 0.25rem 1rem;
  margin: 2rem 0 0.75rem;
}

.table-heading h2 {
  margin: 0;
  font-size: 1.25rem;
}

.summary {
  color: var(--p-text-muted-color);
}

.only-differing {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  margin-left: auto;
}

/* A row whose results differ between the runs stands out. */
.comparison :deep(tr.differs) > td {
  background: color-mix(in srgb, var(--p-orange-500) 12%, transparent);
}

.comparison :deep(.expander) {
  width: 3rem;
}

.case-id {
  display: block;
  font-weight: 600;
  white-space: nowrap;
}

.case-action {
  display: block;
  font-size: 0.875rem;
}

.column-head {
  display: flex;
  flex-direction: column;
  white-space: nowrap;
}

.column-head small {
  font-weight: normal;
  color: var(--p-text-muted-color);
}

.cell {
  display: inline-flex;
  align-items: center;
  gap: 0.5rem;
  white-space: nowrap;
}

.duration,
.muted {
  color: var(--p-text-muted-color);
}

.steps {
  display: flex;
  flex-direction: column;
  gap: 1rem;
  padding: 0.25rem 0;
}

.expected {
  margin: 0;
}

.step {
  padding-left: 0.75rem;
  border-left: 3px solid var(--p-content-border-color);
}

.step.differs {
  border-left-color: var(--p-orange-500);
}

.step h3 {
  margin: 0 0 0.25rem;
  font-size: 1rem;
}

.command {
  display: block;
  margin-bottom: 0.5rem;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.step-results {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(14rem, 1fr));
  gap: 0.5rem 1rem;
  margin: 0;
  padding: 0;
  list-style: none;
}

.step-result {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.375rem 0.5rem;
  min-width: 0;
}

.step-run {
  font-weight: 600;
}

.exit {
  font-family: monospace;
}

.step-summary {
  flex: 1 0 100%;
  font-size: 0.875rem;
}

.output {
  flex: 1 0 100%;
  margin: 0;
  padding: 0.5rem;
  max-height: 10rem;
  overflow: auto;
  font-size: 0.8125rem;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  background: var(--p-content-hover-background);
  border-radius: var(--p-content-border-radius);
}

.errors {
  border-left: 3px solid var(--p-orange-500);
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

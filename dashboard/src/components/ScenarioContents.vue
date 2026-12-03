<script setup lang="ts">
// A saved scenario's contents (tasks 5.5.6 and 5.5.3): its ID, target template, vulnerability,
// approval decision, where an AI draft came from (3.7), description, environment settings, its tool
// container (2.6.2) and test cases, each with its steps (2.6.1): the exact commands a run would carry
// out and where, which is what a reviewer approves. For a draft the AI wrote, what a reviewer should
// look at in a step is under it (the draft's review flags). A scenario's page and its review page both
// show a scenario this way, so they always agree on what it holds.
//
// Usage: <ScenarioContents :detail="detail" />, or :show-decision="false" to leave the Decision out,
// as the review page does while the scenario is still waiting for one.
import { computed } from 'vue'
import Column from 'primevue/column'
import DataTable from 'primevue/datatable'

import type { SavedScenarioDetail, ScenarioTestStep, StepFlag } from '@/api/types'
import { formatDateTime, formatUtc } from '@/utils/format'
import { passCheckText, placeText, timeLimitText } from '@/utils/scenarioSteps'

const props = withDefaults(
  defineProps<{
    /** The scenario and its approval decision, as GET /api/scenarios/{scenario_id} answers them. */
    detail: SavedScenarioDetail
    /** Whether to show the Decision field. */
    showDecision?: boolean
  }>(),
  { showDecision: true },
)

// The scenario's environment settings as [name, value] pairs, in the order the API sends them.
const settings = computed(() => Object.entries(props.detail.scenario.environment_config))

// The Docker image a run starts as the tool container (2.6.2), or undefined when the scenario has none.
const toolImage = computed(() => props.detail.scenario.environment_config.tool_image)

// Under a step's command: where it runs (only said when there's a tool container), when it passes,
// and its time limit.
function checkText(step: ScenarioTestStep): string {
  const place = placeText(step, toolImage.value !== undefined)
  return [place, passCheckText(step), `${timeLimitText(step)}.`].filter(Boolean).join(' ')
}

// Where an AI draft came from (3.7), or undefined for a scenario a person wrote.
const origin = computed(() => props.detail.ai ?? undefined)

// What to look at in each step of a draft the AI wrote, by test case and step number (from 1).
function flagsFor(testCaseId: string, step: number): StepFlag[] {
  return (origin.value?.flags ?? []).filter((flag) => flag.test_case_id === testCaseId && flag.step === step)
}
</script>

<template>
  <dl class="scenario-fields">
    <div>
      <dt>ID</dt>
      <dd class="wrap">{{ detail.scenario.scenario_id }}</dd>
    </div>
    <div>
      <dt>Target template</dt>
      <dd>{{ detail.scenario.target_template }}</dd>
    </div>
    <div>
      <dt>Vulnerability</dt>
      <dd>
        {{ detail.scenario.vulnerability.name }} {{ detail.scenario.vulnerability.version }}
        <span v-if="detail.scenario.vulnerability.id" class="muted">{{ detail.scenario.vulnerability.id }}</span>
      </dd>
    </div>
    <!-- Who decided and when, in the viewer's local time with the exact UTC time on hover. -->
    <div v-if="showDecision" class="wide-field">
      <dt>Decision</dt>
      <dd v-if="detail.approval.decided_by">
        {{ detail.approval.approval_status === 'rejected' ? 'Rejected' : 'Approved' }} by
        {{ detail.approval.decided_by }},
        <span :title="formatUtc(detail.approval.decided_at)">{{ formatDateTime(detail.approval.decided_at) }}</span>
        <template v-if="detail.approval.reason">: {{ detail.approval.reason }}</template>
      </dd>
      <dd v-else-if="detail.approval.approval_status === 'pending_approval'">
        Waiting for a person to approve or reject it.
      </dd>
      <dd v-else>Approved when it was saved, since a person wrote it.</dd>
    </div>
    <!-- How Draft with AI made it, for what goal and with which model (3.7). -->
    <div v-if="origin" class="wide-field">
      <dt>Drafted with AI</dt>
      <dd class="wrap">
        <template v-if="origin.mode === 'write'">Written by the AI ({{ origin.model }})</template>
        <template v-else>Copied by the AI planner ({{ origin.model }}) from its template {{ origin.template_id }}</template>
        for the goal “{{ origin.goal }}”.
      </dd>
    </div>
    <div v-if="detail.scenario.description" class="wide-field">
      <dt>Description</dt>
      <dd>{{ detail.scenario.description }}</dd>
    </div>
    <div class="wide-field">
      <dt>Environment settings</dt>
      <dd>
        <ul v-if="settings.length > 0" class="settings">
          <li v-for="[name, value] in settings" :key="name">{{ name }} = {{ value }}</li>
        </ul>
        <template v-else>None</template>
      </dd>
    </div>
    <!-- Any image can be named, so the image a run would download and start is spelled out for the reviewer. -->
    <div v-if="toolImage" class="wide-field">
      <dt>Tool container</dt>
      <dd>
        <code class="image">{{ toolImage }}</code>, started next to the targets on the run's private network,
        which has no internet, and removed with them. Docker downloads the image if this computer doesn't have it.
      </dd>
    </div>
  </dl>

  <h2>Test cases</h2>
  <DataTable :value="detail.scenario.test_cases" data-key="test_case_id">
    <Column field="test_case_id" header="ID" class="nowrap" />
    <Column field="action" header="Action" />
    <Column field="expected_outcome" header="Expected outcome" />
    <!-- In order: each command, where it runs when the scenario has a tool container, then when it
         passes and how long it may take. -->
    <Column header="Steps" class="steps-column">
      <template #body="{ data }">
        <ol v-if="data.steps?.length" class="steps">
          <li v-for="(step, index) in data.steps" :key="index">
            <code class="command">{{ step.command }}</code>
            <span class="check">{{ checkText(step) }}</span>
            <!-- What a reviewer should look at in a step the AI wrote (3.7). -->
            <span v-for="flag in flagsFor(data.test_case_id, Number(index) + 1)" :key="flag.kind" class="flag">
              <span class="pi pi-flag" aria-hidden="true" /> {{ flag.message }}
            </span>
          </li>
        </ol>
        <span v-else class="no-steps">None, so a run records it as not run and ends as Failed.</span>
      </template>
    </Column>
  </DataTable>
</template>

<style scoped>
/* Fields side by side, wrapping onto more rows in narrow windows. Styled like the run detail page. */
.scenario-fields {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(11rem, 1fr));
  gap: 1rem 2rem;
  margin: 0.5rem 0 1rem;
  padding: 1rem 1.25rem;
  background: var(--p-content-background);
  border: 1px solid var(--p-content-border-color);
  border-radius: var(--p-content-border-radius);
}

.scenario-fields dt {
  font-size: 0.875rem;
  color: var(--p-text-muted-color);
  margin-bottom: 0.25rem;
}

.scenario-fields dd {
  margin: 0;
}

/* Longer fields get a row of their own. */
.wide-field {
  grid-column: 1 / -1;
}

.wrap,
.settings {
  overflow-wrap: anywhere;
}

.muted {
  display: block;
  font-size: 0.875rem;
  color: var(--p-text-muted-color);
}

.settings {
  margin: 0;
  padding: 0;
  list-style: none;
}

h2 {
  font-size: 1.125rem;
}

:deep(.nowrap) {
  white-space: nowrap;
}

/* Commands are the widest part, so their column gets the most room. */
:deep(.steps-column) {
  min-width: 16rem;
  width: 40%;
}

.steps {
  margin: 0;
  padding-left: 1.25rem;
}

.steps li + li {
  margin-top: 0.75rem;
}

/* A command as it's run: monospaced, its own line breaks kept, and long ones wrapped. */
.command {
  display: block;
  padding: 0.125rem 0.375rem;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 0.875rem;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  background: var(--p-content-hover-background);
  border-radius: var(--p-content-border-radius);
}

.check,
.no-steps {
  display: block;
  margin-top: 0.25rem;
  font-size: 0.875rem;
  color: var(--p-text-muted-color);
}

/* A review flag, in the theme's orange: darker in light mode so it's easy to read. */
.flag {
  display: flex;
  align-items: baseline;
  gap: 0.375rem;
  margin-top: 0.25rem;
  font-size: 0.875rem;
  color: var(--p-orange-700);
}

@media (prefers-color-scheme: dark) {
  .flag {
    color: var(--p-orange-300);
  }
}

.image {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  overflow-wrap: anywhere;
}
</style>

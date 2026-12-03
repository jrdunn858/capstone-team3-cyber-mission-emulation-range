<script setup lang="ts">
// New scenario page (task 5.5.2): a form for writing a scenario, drawn from the scenario format, and
// Save. A scenario a person writes is saved approved, so it can be run straight away: once it's
// saved, its page opens, with Run, and it's in the Scenarios list.
//
// The format and what's typed are in the scenario form store, which loads the format from the API
// (GET /api/scenarios/schema), or in mock mode from the repo's own data/scenario.schema.json. While it
// loads, or if it can't be loaded, the page shows a loading or error state instead. Save stays
// disabled while the form finds a problem. Each field shows its problems once the operator has been
// in it, and the line by Save says how many fields are left, with a link that shows them all.
// Problems the backend finds on Save show under their fields too, and anything else above Save.
//
// The target template is a dropdown of the templates saving accepts, which the format lists. Above
// the form, "Start from an example" fills it from one of the examples the API lists (the repo's
// example files and the AI planner's templates), with the ID and name left for the operator's own. If
// they've typed anything since the form was emptied or filled, it asks before replacing it.
//
// Above that, Draft with AI drafts a scenario in one of two ways. From a template, the AI planner drafts
// one for a goal its templates support, offered as a list, since other wording fails there. Written by
// the AI (3.7), the operator describes the test in their own words and the AI writes the test cases and
// their commands. Either way the draft is saved waiting for approval, never through the form's Save,
// and its review page opens, where an AI-written draft's commands are read, and can be tried, before
// anyone approves it. What's typed in the form stays in the store, so Back finds it as it was.
//
// Each test case's steps (2.6.1), and the profile and replicas dropdowns, are drawn from the format
// like any other field.
import { computed, nextTick, provide, ref } from 'vue'
import { useRouter } from 'vue-router'
import { storeToRefs } from 'pinia'
import Button from 'primevue/button'
import Message from 'primevue/message'
import ProgressSpinner from 'primevue/progressspinner'
import Select from 'primevue/select'
import SelectButton from 'primevue/selectbutton'
import Textarea from 'primevue/textarea'

import type { DraftMode, ExampleScenario } from '@/api/types'
import ErrorMessage from '@/components/ErrorMessage.vue'
import SchemaField from '@/components/SchemaField.vue'
import { SCHEMA_FORM, fieldId } from '@/components/schemaForm'
import { useScenarioFormStore } from '@/stores/scenarioForm'
import { withoutSteps } from '@/utils/scenarioSteps'

const store = useScenarioFormStore()
// storeToRefs keeps the state reactive when it is pulled out of the store.
const {
  schema,
  draft,
  loading,
  error,
  saving,
  saveError,
  problems,
  unplacedProblems,
  fieldsToFix,
  showAll,
  examples,
  examplesError,
  changed,
  startedFrom,
  drafting,
  draftError,
  draftErrorDetail,
  goalGroups,
} = storeToRefs(store)
const router = useRouter()

/** How Draft with AI drafts: from one of the AI planner's templates, or written by the AI (3.7). */
const mode = ref<DraftMode>('template')

/** The ways to draft, as the choice above the goal shows them. */
const MODES: { label: string; value: DraftMode }[] = [
  { label: 'From a template', value: 'template' },
  { label: 'Written by the AI', value: 'write' },
]

/** The longest goal the drafts endpoint takes (ScenarioGenerateRequest in the backend). */
const GOAL_MAX = 1000

/** The goal chosen from the templates' list for Draft with AI, or null. */
const goal = ref<string | null>(null)

/** The goal typed for the AI to write a draft for (3.7). */
const ownGoal = ref('')

/** The goal Draft with AI would send now, in the chosen way, or null when there isn't one yet. */
const goalToSend = computed(() => (mode.value === 'write' ? ownGoal.value.trim() || null : goal.value))

/** The goals as Draft with AI's list shows them: under each AI template's name, shown as "Template: <name>". */
const goalOptions = computed(() =>
  goalGroups.value.map(({ label, goals }) => ({
    label,
    items: goals.map((supported) => ({ label: supported, value: supported })),
  })),
)

/** Why Draft with AI has no goals to offer, once the examples have loaded, or null when it has some. */
const noGoals = computed(() => {
  if (examples.value === null || goalOptions.value.length > 0) return null
  return examplesError.value
    ? "No goals to draft for: the AI planner's templates couldn't be loaded."
    : "No goals to draft for: none of the AI planner's templates lists one."
})

/** Draft a scenario for the goal, in the chosen way, then open its review page, where it waits for approval. */
async function draftWithAi() {
  if (!goalToSend.value) return
  const scenarioId = await store.draftWithAi(goalToSend.value, mode.value)
  // Open the review page unless the operator has gone to another page in the meantime. The New scenario
  // page stays in the history, so Back returns to the form.
  if (scenarioId !== null && router.currentRoute.value.name === 'scenario-new') {
    await router.push({ name: 'scenario-review', params: { scenarioId } })
  }
}

/** An example's value in the list: its source and ID, which together are unique. */
function exampleKey(example: ExampleScenario): string {
  return `${example.source}:${example.example_id}`
}

/**
 * An example's name in the list. One with a test case that has no steps says so: saved and run as it
 * is, its run ends as Failed, since a test case without steps isn't run.
 */
function exampleLabel(example: ExampleScenario): string {
  const { scenario_name: name, test_cases: testCases } = example.scenario
  const missing = withoutSteps(testCases)
  if (missing === 0) return name
  return missing === testCases.length ? `${name} (no steps)` : `${name} (some test cases have no steps)`
}

/**
 * The examples as the list shows them, by name: the example files, then the AI planner's templates.
 * In each group, the ones whose test cases all have steps come first, in the API's order, so the
 * first example can be saved and run as it is.
 */
const exampleGroups = computed(() =>
  [
    { label: 'Examples', source: 'example_file' },
    { label: 'AI planner templates', source: 'ai_template' },
  ]
    .map(({ label, source }) => {
      const listed = (examples.value ?? []).filter((example) => example.source === source)
      const complete = (example: ExampleScenario) => withoutSteps(example.scenario.test_cases) === 0
      return {
        label,
        items: [...listed.filter(complete), ...listed.filter((example) => !complete(example))].map((example) => ({
          key: exampleKey(example),
          label: exampleLabel(example),
        })),
      }
    })
    .filter((group) => group.items.length > 0),
)

/** An example picked after the operator has typed something: it waits until they say to replace it. */
const pending = ref<ExampleScenario | null>(null)

/** The list shows the example waiting to replace what's typed, or else the one the form was filled from. */
const pickedKey = computed(() => {
  const example = pending.value ?? startedFrom.value
  return example ? exampleKey(example) : null
})

/**
 * Set when a choice from the list has just filled the form. The list puts the focus back on itself as
 * it closes, so the ID gets the focus once it has (listClosed).
 */
let focusIdWhenClosed = false

/** An example was picked from the list: fill the form with it, or ask first if something's been typed. */
function pick(key: string | null) {
  const example = examples.value?.find((candidate) => exampleKey(candidate) === key)
  if (!example) return
  if (changed.value) {
    pending.value = example
    return
  }
  fill(example)
  focusIdWhenClosed = true
}

/** The list has closed: if its choice filled the form, go to the ID, which is left for the operator's own. */
function listClosed() {
  if (!focusIdWhenClosed) return
  focusIdWhenClosed = false
  focusId()
}

/** Replace what's typed with the example waiting for it, and go to the ID. */
async function replace(example: ExampleScenario) {
  fill(example)
  await nextTick()
  focusId()
}

function fill(example: ExampleScenario) {
  pending.value = null
  store.startFrom(example)
}

function focusId() {
  document.getElementById(fieldId('scenario_id'))?.focus()
}

provide(SCHEMA_FORM, {
  messagesFor: (field) => store.messagesFor(field),
  visit: (field) => store.visit(field),
  edited: (field) => store.edited(field),
  reshaped: () => store.reshaped(),
})

// Load the format when the page opens. What was typed before is kept if the format hasn't changed.
store.load()

/** Save, then open the saved scenario. If it wasn't saved, the form shows why. */
async function save() {
  const scenarioId = await store.save()
  if (scenarioId === null) {
    if (problems.value.length > 0) focusFirstProblem()
    return
  }
  // Open the scenario in this page's place, so Back doesn't come back to an empty form, unless the
  // operator has gone to another page in the meantime.
  if (router.currentRoute.value.name === 'scenario-new') {
    await router.replace({ name: 'scenario-detail', params: { scenarioId } })
  }
}

/** Show every problem, and go to the first one. */
async function showProblems() {
  showAll.value = true
  await nextTick()
  focusFirstProblem()
}

function focusFirstProblem() {
  const field = problems.value[0]?.field
  if (field) document.getElementById(fieldId(field))?.focus()
}
</script>

<template>
  <h1>New scenario</h1>
  <p class="intro">
    Write down what to test and how to tell it worked, or have the AI draft it. A scenario you write here is
    saved as approved, so it can be run straight away. An AI draft waits for your approval first.
  </p>

  <!-- Error: the format couldn't be loaded, so there's nothing to draw the form from. -->
  <ErrorMessage v-if="error" :message="error" :loading="loading" @retry="store.load()" />

  <div v-else-if="!schema || !draft" class="loading">
    <ProgressSpinner stroke-width="4" aria-label="Loading the scenario format" class="spinner" />
  </div>

  <form v-else novalidate @submit.prevent="save">
    <!-- Draft with AI: from one of the AI planner's templates, or written by the AI (3.7), saved waiting
         for approval. -->
    <section class="draft-ai" aria-labelledby="draft-ai-heading">
      <h2 id="draft-ai-heading"><span class="pi pi-sparkles" aria-hidden="true" /> Draft with AI</h2>
      <SelectButton
        v-model="mode"
        :options="MODES"
        option-label="label"
        option-value="value"
        :allow-empty="false"
        :disabled="drafting || saving"
        aria-label="How the AI drafts"
        class="draft-mode"
      />
      <template v-if="mode === 'template'">
        <p id="draft-ai-help" class="help">
          Choose a goal, and the AI planner drafts a scenario for it from one of its templates. The draft is saved
          waiting for your approval, and opens for you to review. The form below stays as it is.
        </p>
        <label for="draft-goal">Goal</label>
      </template>
      <template v-else>
        <p id="draft-ai-help" class="help">
          Describe what to test in your own words, and the AI writes the test cases and the commands that check them
          on today's target. The draft is saved waiting for your approval and opens for you to review. Read every
          command there before you approve it; you can try it on a temporary range first. The form below stays as it is.
        </p>
        <label for="draft-own-goal">What to test</label>
      </template>
      <div class="draft-ai-row">
        <Select
          v-if="mode === 'template'"
          v-model="goal"
          input-id="draft-goal"
          :options="goalOptions"
          option-group-label="label"
          option-group-children="items"
          option-label="label"
          option-value="value"
          placeholder="Choose a goal"
          :loading="examples === null"
          :disabled="drafting || saving || goalOptions.length === 0"
          aria-describedby="draft-ai-help"
          class="draft-goal"
        >
          <!-- A template's name heads its goals. It's marked as a template, since on its own it reads like
               a goal that can't be picked. -->
          <template #optiongroup="{ option }">
            <span class="goal-template">
              <span class="pi pi-clone" aria-hidden="true" />
              <span>Template: {{ option.label }}</span>
            </span>
          </template>
        </Select>
        <Textarea
          v-else
          id="draft-own-goal"
          v-model="ownGoal"
          :maxlength="GOAL_MAX"
          rows="3"
          auto-resize
          placeholder="For example: check that the lab profile's configuration names the lab hostname"
          :disabled="drafting || saving"
          aria-describedby="draft-ai-help draft-own-goal-count"
          class="draft-goal"
        />
        <Button
          type="button"
          label="Draft with AI"
          icon="pi pi-sparkles"
          :loading="drafting"
          :disabled="!goalToSend || drafting || saving"
          @click="draftWithAi"
        />
      </div>
      <small v-if="mode === 'write'" id="draft-own-goal-count" class="help">
        {{ ownGoal.length.toLocaleString('en-US') }} of {{ GOAL_MAX.toLocaleString('en-US') }} characters
      </small>
      <!-- Kept in the page, so a screen reader announces the text when drafting starts. -->
      <small class="help" role="status">{{ drafting ? 'Drafting… this can take a minute or two.' : '' }}</small>
      <small v-if="noGoals && mode === 'template'" class="help">{{ noGoals }}</small>
      <Message v-if="draftError" severity="error" icon="pi pi-exclamation-triangle" class="draft-error">
        {{ draftError }}
        <!-- The API's own words, for whoever looks into it: closed until asked for, since they name
             settings or quote the scenario validator. -->
        <details v-if="draftErrorDetail" class="draft-error-detail">
          <summary>Technical details</summary>
          {{ draftErrorDetail }}
        </details>
      </Message>
    </section>

    <h2 class="write-heading">Write it yourself</h2>

    <!-- Start from an example: fills the form with it, asking first if something's been typed. -->
    <div class="start-from">
      <label for="start-from">Start from an example<span class="optional"> (optional)</span></label>
      <Select
        input-id="start-from"
        :model-value="pickedKey"
        :options="exampleGroups"
        option-group-label="label"
        option-group-children="items"
        option-label="label"
        option-value="key"
        placeholder="Choose an example"
        :loading="examples === null"
        :disabled="saving || drafting || examples?.length === 0"
        aria-describedby="start-from-help"
        class="start-from-list"
        @update:model-value="pick"
        @hide="listClosed"
      />
      <small id="start-from-help" class="help">
        Fills the form with the example, ready to change. Its ID and name are left for you to fill in.
      </small>
      <small v-if="examplesError" class="problem">
        <span class="pi pi-exclamation-circle" aria-hidden="true" /> The examples couldn't be loaded. {{ examplesError }}
      </small>
      <Message v-if="pending" severity="warn" icon="pi pi-exclamation-triangle" class="replace">
        Replace what you've typed with “{{ pending.scenario.scenario_name }}”?
        <div class="replace-actions">
          <Button label="Replace" size="small" @click="replace(pending)" />
          <Button label="Keep what I typed" size="small" severity="secondary" text @click="pending = null" />
        </div>
      </Message>
    </div>

    <!-- Nothing can be changed while it's being saved. -->
    <fieldset class="fields" :disabled="saving">
      <SchemaField v-model="draft" :root="schema" :node="schema" path="" name="" :required="true" />
    </fieldset>

    <!-- Why the backend didn't save it, when that isn't a problem with one field. -->
    <Message
      v-if="saveError || unplacedProblems.length > 0"
      severity="error"
      icon="pi pi-exclamation-triangle"
      class="save-error"
    >
      The scenario wasn't saved.
      <template v-if="saveError">{{ saveError }}</template>
      <ul v-if="unplacedProblems.length > 0">
        <li v-for="(problem, index) in unplacedProblems" :key="index">{{ problem.message }}</li>
      </ul>
    </Message>

    <div class="save-row">
      <Button
        type="submit"
        label="Save scenario"
        icon="pi pi-save"
        :loading="saving"
        :disabled="fieldsToFix > 0 || drafting"
      />
      <span v-if="fieldsToFix > 0" class="remaining">
        {{ fieldsToFix === 1 ? '1 field' : `${fieldsToFix} fields` }} to fill in or fix before saving.
        <a href="#" @click.prevent="showProblems">Show {{ fieldsToFix === 1 ? 'it' : 'them' }}</a>
      </span>
    </div>
  </form>
</template>

<style scoped>
.intro {
  max-width: 42rem;
}

/* Draft with AI: a framed box above the form, its list and button side by side (one under the other in
   narrow windows). */
.draft-ai {
  display: flex;
  flex-direction: column;
  gap: 0.25rem;
  max-width: 40rem;
  margin-bottom: 1.5rem;
  padding: 1rem;
  border: 1px solid var(--p-content-border-color);
  border-radius: var(--p-content-border-radius);
}

.draft-ai h2,
.write-heading {
  margin: 0 0 0.25rem;
  font-size: 1.125rem;
}

.draft-ai p {
  margin: 0 0 0.5rem;
}

.draft-ai label {
  font-weight: 500;
}

.draft-ai-row {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  gap: 0.5rem;
}

.draft-mode {
  margin-bottom: 0.5rem;
}

.draft-goal {
  flex: 1 1 18rem;
  min-width: 0;
}

/* A template's name heading its goals in the open list, after a template icon that stays on its first
   line when a narrow window wraps it. */
.goal-template {
  display: inline-flex;
  align-items: baseline;
  gap: 0.4rem;
}

.draft-error {
  margin-top: 0.5rem;
  overflow-wrap: anywhere;
}

/* The API's own words under the message, smaller, and closed until they're asked for. */
.draft-error-detail {
  margin-top: 0.375rem;
  font-size: 0.875rem;
}

.draft-error-detail summary {
  cursor: pointer;
}

.write-heading {
  margin-bottom: 0.75rem;
}

/* Start from an example: its label, list, help and any problem, one under another. */
.start-from {
  display: flex;
  flex-direction: column;
  gap: 0.25rem;
  max-width: 40rem;
  margin-bottom: 1.25rem;
}

.start-from label {
  font-weight: 500;
}

.start-from-list {
  width: 100%;
}

.optional,
.help {
  color: var(--p-text-muted-color);
}

.optional {
  font-weight: 400;
}

.help,
.problem {
  font-size: 0.875rem;
}

/* A problem, in the theme's red: darker in light mode so it's easy to read. */
.problem {
  display: flex;
  align-items: baseline;
  gap: 0.375rem;
  color: var(--p-red-600);
}

@media (prefers-color-scheme: dark) {
  .problem {
    color: var(--p-red-400);
  }
}

.replace {
  margin-top: 0.5rem;
}

.replace-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 0.5rem;
  margin-top: 0.5rem;
}

/* The form's fields, with no frame of their own. */
.fields {
  margin: 0;
  padding: 0;
  min-width: 0;
  border: 0;
}

.save-error {
  max-width: 42rem;
  margin-bottom: 1rem;
  overflow-wrap: anywhere;
}

.save-error ul {
  margin: 0.25rem 0 0;
  padding-left: 1.25rem;
}

/* Save, with what's left to do next to it (wrapping below it in narrow windows). */
.save-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.5rem 1rem;
  margin-bottom: 2rem;
}

.remaining {
  color: var(--p-text-muted-color);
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

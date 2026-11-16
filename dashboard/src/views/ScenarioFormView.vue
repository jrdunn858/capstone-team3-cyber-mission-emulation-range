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
// Each test case has a greyed-out Steps and pass check area (StepsPlaceholder) until 2.6.1
// (SCRUM-251) adds steps to the format. It shows only while the format's test case has just today's
// three fields, so once 2.6.1 adds some, the form draws them like any other field instead.
import { nextTick, provide } from 'vue'
import { useRouter } from 'vue-router'
import { storeToRefs } from 'pinia'
import Button from 'primevue/button'
import Message from 'primevue/message'
import ProgressSpinner from 'primevue/progressspinner'

import type { SchemaNode } from '@/api/types'
import ErrorMessage from '@/components/ErrorMessage.vue'
import SchemaField from '@/components/SchemaField.vue'
import StepsPlaceholder from '@/components/StepsPlaceholder.vue'
import { SCHEMA_FORM, fieldId } from '@/components/schemaForm'
import { useScenarioFormStore } from '@/stores/scenarioForm'
import { wordingPath } from '@/utils/scenarioFieldText'

const store = useScenarioFormStore()
// storeToRefs keeps the state reactive when it is pulled out of the store.
const { schema, draft, loading, error, saving, saveError, problems, unplacedProblems, fieldsToFix, showAll } =
  storeToRefs(store)
const router = useRouter()

/** A test case's fields before 2.6.1. While the format's test case has only these, it shows the steps placeholder. */
const TEST_CASE_FIELDS_TODAY = ['test_case_id', 'action', 'expected_outcome']

/** Whether a test case's part of the format has just today's fields. */
function hasTodaysFieldsOnly(part: SchemaNode): boolean {
  const names = Object.keys(part.properties ?? {})
  return names.length === TEST_CASE_FIELDS_TODAY.length && TEST_CASE_FIELDS_TODAY.every((name) => names.includes(name))
}

provide(SCHEMA_FORM, {
  messagesFor: (field) => store.messagesFor(field),
  visit: (field) => store.visit(field),
  edited: (field) => store.edited(field),
  reshaped: () => store.reshaped(),
  after: (path, part) => (wordingPath(path) === 'test_cases[]' && hasTodaysFieldsOnly(part) ? StepsPlaceholder : null),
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
    Write down what to test and how to tell it worked. A scenario you write here is saved as approved, so it
    can be run straight away.
  </p>

  <!-- Error: the format couldn't be loaded, so there's nothing to draw the form from. -->
  <ErrorMessage v-if="error" :message="error" :loading="loading" @retry="store.load()" />

  <div v-else-if="!schema || !draft" class="loading">
    <ProgressSpinner stroke-width="4" aria-label="Loading the scenario format" class="spinner" />
  </div>

  <form v-else novalidate @submit.prevent="save">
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
      <Button type="submit" label="Save scenario" icon="pi pi-save" :loading="saving" :disabled="fieldsToFix > 0" />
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

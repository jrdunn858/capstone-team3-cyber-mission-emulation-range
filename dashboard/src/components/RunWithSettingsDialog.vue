<script setup lang="ts">
// Run with… on a scenario's page (5.8.3, 5.8.4): run the scenario with another profile or number of
// targets than its own, or with each of several settings, one after another, to compare the runs.
//
// Each row is one run's settings, starting from the scenario's own. Add settings adds a row with the
// next profile or number of targets not taken yet, up to MAX_SETTINGS. Two rows that give the same
// environment can't be run, so Run is off until they differ. The page sends the request and opens the
// run, or the comparison (5.8.1) for more than one; while it's being sent the dialog is busy, and if
// it fails the dialog stays open with the API's message.
//
// Usage: <RunWithSettingsDialog v-model:visible="shown" :own="ownSettings" :busy="starting"
//          :error="startError" @run="runWith" />
import { computed, ref, watch } from 'vue'
import Button from 'primevue/button'
import Dialog from 'primevue/dialog'
import InputNumber from 'primevue/inputnumber'
import Message from 'primevue/message'
import Select from 'primevue/select'

import {
  MAX_SETTINGS,
  PROFILE_CHOICES,
  REPLICAS_MAX,
  REPLICAS_MIN,
  nextSettings,
  repeatedSettings,
  type ChosenSettings,
} from '@/utils/runSettings'

const visible = defineModel<boolean>('visible', { required: true })

const props = defineProps<{
  /** The scenario's own settings, which the first row starts from. */
  own: ChosenSettings
  /** True while the page is starting the run or runs. */
  busy: boolean
  /** Why the last start failed, in the API's words, or null. */
  error: string | null
}>()

const emit = defineEmits<{
  /** Run with these settings, in this order: one run, or one each to compare. */
  run: [settings: ChosenSettings[]]
}>()

/** The settings being chosen, one per run. */
const rows = ref<ChosenSettings[]>([])

// Each time the dialog opens, it starts again from the scenario's own settings.
watch(
  visible,
  (shown) => {
    if (shown) rows.value = [{ ...props.own }]
  },
  { immediate: true },
)

/** The settings Add settings would add, or null when there's no room or no choice left. */
const next = computed(() => (rows.value.length < MAX_SETTINGS ? nextSettings(rows.value) : null))

/** The numbers of two rows that give the same environment, or null. */
const repeated = computed(() => repeatedSettings(rows.value))

const runLabel = computed(() => (rows.value.length > 1 ? 'Run each and compare' : 'Run'))

function add() {
  if (next.value) rows.value.push(next.value)
}

function remove(index: number) {
  rows.value.splice(index, 1)
}

function run() {
  if (repeated.value || props.busy) return
  emit(
    'run',
    rows.value.map((row) => ({ ...row })),
  )
}
</script>

<template>
  <Dialog
    v-model:visible="visible"
    modal
    header="Run with other settings"
    :closable="!busy"
    :close-on-escape="!busy"
    :style="{ width: '36rem', maxWidth: 'calc(100vw - 2rem)' }"
  >
    <p class="intro">
      Choose the profile and the number of targets for the run. With more than one, each is run in turn, and the
      comparison opens to show which test cases and commands passed or failed with each. The tool image is always the
      scenario's own.
    </p>

    <ol class="rows">
      <li v-for="(row, index) in rows" :key="index" class="row">
        <span class="row-name">Settings {{ index + 1 }}</span>
        <div class="field">
          <label :id="`run-with-profile-label-${index}`" :for="`run-with-profile-${index}`">Profile</label>
          <!-- Named by its label, so a screen reader says "Profile" rather than only the choice. -->
          <Select
            v-model="row.profile"
            :input-id="`run-with-profile-${index}`"
            :aria-labelledby="`run-with-profile-label-${index}`"
            :options="[...PROFILE_CHOICES]"
            :disabled="busy"
            class="profile"
          />
        </div>
        <div class="field">
          <label :for="`run-with-replicas-${index}`">Targets</label>
          <InputNumber
            v-model="row.replicas"
            :input-id="`run-with-replicas-${index}`"
            :min="REPLICAS_MIN"
            :max="REPLICAS_MAX"
            :allow-empty="false"
            show-buttons
            :disabled="busy"
            input-class="replicas"
          />
        </div>
        <Button
          v-if="rows.length > 1"
          icon="pi pi-times"
          severity="secondary"
          text
          rounded
          :aria-label="`Remove settings ${index + 1}`"
          :disabled="busy"
          class="remove"
          @click="remove(index)"
        />
      </li>
    </ol>

    <Button
      label="Add settings"
      icon="pi pi-plus"
      severity="secondary"
      text
      :disabled="busy || next === null"
      @click="add"
    />

    <Message v-if="repeated" severity="warn" icon="pi pi-exclamation-triangle" class="message">
      Settings {{ repeated[0] }} and {{ repeated[1] }} give the same environment. Change one, or remove it.
    </Message>
    <Message v-if="error" severity="error" icon="pi pi-exclamation-triangle" class="message">
      {{ rows.length > 1 ? "The runs weren't started." : "The run wasn't started." }} {{ error }}
    </Message>

    <template #footer>
      <Button label="Cancel" severity="secondary" text :disabled="busy" @click="visible = false" />
      <Button :label="runLabel" icon="pi pi-play" :loading="busy" :disabled="repeated !== null" @click="run" />
    </template>
  </Dialog>
</template>

<style scoped>
.intro {
  margin-top: 0;
}

.rows {
  margin: 0 0 0.5rem;
  padding: 0;
  list-style: none;
}

/* One run's settings on a line: its name, the profile, the number of targets and Remove. In a narrow
   window the fields go under the name. */
.row {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  gap: 0.5rem 1rem;
  padding: 0.75rem 0;
  border-bottom: 1px solid var(--p-content-border-color);
}

.row-name {
  flex: 1 0 100%;
  font-weight: 600;
}

.field {
  display: flex;
  flex-direction: column;
  gap: 0.25rem;
}

.field label {
  font-size: 0.875rem;
  color: var(--p-text-muted-color);
}

.profile {
  min-width: 9rem;
}

/* Wide enough for the number beside its stacked buttons, which take the right of the field. */
:deep(.replicas) {
  width: 6.5rem;
}

.remove {
  margin-left: auto;
}

.message {
  margin-top: 0.75rem;
}
</style>

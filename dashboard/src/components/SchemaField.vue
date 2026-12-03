<script setup lang="ts">
// One part of the New scenario form (task 5.5.2), drawn from its part of the scenario format: a group
// of fields, a list of items with Add and Remove, settings as names and values (with any the format
// names, such as a profile, as fields of their own above them), or one text, number, choice or
// yes-or-no field. Groups and lists draw their parts with this component too, so the whole
// form comes from the format, however deep it goes. A part the form can't draw says so, and is left
// out of what's sent. Each field shows its problems under it.
//
// Usage: <SchemaField v-model="draft" :root="schema" :node="schema" path="" name="" required />, in a
// page that provides SCHEMA_FORM (components/schemaForm.ts), as ScenarioFormView does. A group, a list
// or settings is changed in place; a single field's value is replaced.
import { computed, inject } from 'vue'
import Button from 'primevue/button'
import Checkbox from 'primevue/checkbox'
import InputNumber from 'primevue/inputnumber'
import InputText from 'primevue/inputtext'
import Select from 'primevue/select'
import Textarea from 'primevue/textarea'

import type { ScenarioSchema, SchemaNode } from '@/api/types'
import { API_DOCS_URL } from '@/help/lifecycle'
import { SCHEMA_FORM, fieldId, type SchemaForm } from '@/components/schemaForm'
import { fieldText } from '@/utils/scenarioFieldText'
import {
  emptyValue,
  fieldsOf,
  joinPath,
  kindOf,
  requires,
  resolve,
  settingPath,
  type NamedSettings,
  type SettingRow,
} from '@/utils/scenarioFormat'

const props = defineProps<{
  /** The whole format, for following $ref. */
  root: ScenarioSchema
  /** This field's part of the format, before following $ref. */
  node: SchemaNode | undefined
  /** This field's path, as the API's errors name it: '' for the whole scenario, "test_cases[0].action". */
  path: string
  /** Its name in its group, for its label; '' for an item of a list. */
  name: string
  required: boolean
  /** The label to use instead of its own, e.g. "Test case 2" for an item of a list. */
  label?: string
  /** True for an item of a list, whose title the list shows above it. */
  inList?: boolean
}>()

/**
 * The field's value: an object for a group, an array for a list, setting rows for settings, and for
 * named settings the named ones' values and rows for the others (NamedSettings).
 */
const model = defineModel<unknown>({ required: true })

const provided = inject(SCHEMA_FORM)
if (!provided) throw new Error('SchemaField must be inside a form that provides SCHEMA_FORM')
const form: SchemaForm = provided

const part = computed(() => resolve(props.root, props.node))
const kind = computed(() => kindOf(props.root, props.node))
const text = computed(() => fieldText(props.path, props.name, part.value))
const label = computed(() => props.label ?? text.value.label)
const id = computed(() => fieldId(props.path))
const helpId = computed(() => `${id.value}-help`)
const problemId = computed(() => `${id.value}-problem`)
const messages = computed(() => form.messagesFor(props.path))
/** The help and problem texts that describe the input, for screen readers. */
const describedBy = computed(
  () => [text.value.help ? helpId.value : '', messages.value.length > 0 ? problemId.value : ''].join(' ').trim() || undefined,
)

// A group: its fields in the format's order. A fixed value, such as the format version, is sent but not shown.
const group = computed(() => model.value as Record<string, unknown>)
const shownFields = computed(() =>
  fieldsOf(props.root, props.node).filter(([, child]) => kindOf(props.root, child) !== 'fixed'),
)

// A list: its items, never fewer than the format's minItems.
const items = computed(() => model.value as unknown[])
const itemNode = computed(() => part.value?.items)
const itemIsGroup = computed(() => kindOf(props.root, itemNode.value) === 'group')
const itemLabel = computed(() => text.value.itemLabel ?? resolve(props.root, itemNode.value)?.title ?? 'Item')
const minItems = computed(() => part.value?.minItems ?? 0)
const maxItems = computed(() => part.value?.maxItems ?? Number.POSITIVE_INFINITY)

function addItem() {
  items.value.push(emptyValue(props.root, itemNode.value))
  form.reshaped()
}

function removeItem(index: number) {
  items.value.splice(index, 1)
  form.reshaped()
}

// Settings: rows of a name and a value, sent as an object. Named settings have the ones the format
// names as fields, and rows for the others.
const named = computed(() => (model.value as NamedSettings).named)
const rows = computed(() =>
  kind.value === 'named-settings' ? (model.value as NamedSettings).rows : (model.value as SettingRow[]),
)

function addRow() {
  rows.value.push({ name: '', value: '' })
  form.reshaped()
}

function removeRow(index: number) {
  rows.value.splice(index, 1)
  form.reshaped()
}

// A single field. Each kind of input gets its value in its own type.
function change(value: unknown) {
  model.value = value
  form.edited(props.path)
}

const textValue = computed({
  get: () => (typeof model.value === 'string' ? model.value : ''),
  set: (value: string | undefined) => change(value ?? ''),
})
const numberValue = computed({
  get: () => (typeof model.value === 'number' ? model.value : null),
  set: (value: number | null) => change(value),
})
const choiceValue = computed({
  get: () => model.value as string | number | null,
  set: (value: string | number | null | undefined) => change(value ?? null),
})
const yesNoValue = computed({
  get: () => model.value === true,
  set: (value: boolean) => change(value),
})
// A choice's values, each shown in the wording's own words when it has some ("Command" for
// CLI_COMMAND). The value is what's kept and sent.
const choices = computed(() =>
  ((part.value?.enum ?? []) as (string | number)[]).map((value) => ({
    value,
    label: text.value.choiceLabels?.[String(value)] ?? String(value),
  })),
)
</script>

<template>
  <!-- The whole scenario, or an item of a list such as a test case or a step: its fields, one after another. -->
  <template v-if="kind === 'group' && (path === '' || inList)">
    <!--
      Problems with the item as a whole, such as a field the format doesn't have, which no field of its
      own can show. The first can take focus, so Save can bring the operator to it.
    -->
    <p
      v-for="(message, index) in messages"
      :id="index === 0 ? id : undefined"
      :key="index"
      class="problem"
      tabindex="-1"
    >
      <span class="pi pi-exclamation-circle" aria-hidden="true" /> {{ message }}
    </p>
    <SchemaField
      v-for="[fieldName, child] in shownFields"
      :key="fieldName"
      v-model="group[fieldName]"
      :root="root"
      :node="child"
      :path="joinPath(path, fieldName)"
      :name="fieldName"
      :required="requires(root, node, fieldName)"
    />
  </template>

  <!-- A group of fields, such as the vulnerability. -->
  <fieldset v-else-if="kind === 'group'" :id="id" class="group" tabindex="-1">
    <legend>{{ label }}<span v-if="!required" class="optional"> (optional)</span></legend>
    <p v-if="text.help" class="help">{{ text.help }}</p>
    <p v-for="(message, index) in messages" :key="index" class="problem">
      <span class="pi pi-exclamation-circle" aria-hidden="true" /> {{ message }}
    </p>
    <SchemaField
      v-for="[fieldName, child] in shownFields"
      :key="fieldName"
      v-model="group[fieldName]"
      :root="root"
      :node="child"
      :path="joinPath(path, fieldName)"
      :name="fieldName"
      :required="requires(root, node, fieldName)"
    />
  </fieldset>

  <!-- A list, such as the test cases: each item under its title, with Remove, then Add. -->
  <fieldset v-else-if="kind === 'list'" :id="id" class="group" tabindex="-1">
    <legend>{{ label }}<span v-if="!required" class="optional"> (optional)</span></legend>
    <p v-if="text.help" class="help">{{ text.help }}</p>
    <p v-for="(message, index) in messages" :key="index" class="problem">
      <span class="pi pi-exclamation-circle" aria-hidden="true" /> {{ message }}
    </p>
    <div v-for="(_, index) in items" :key="index" class="item">
      <div class="item-title">
        <h3>{{ itemLabel }} {{ index + 1 }}</h3>
        <Button
          label="Remove"
          icon="pi pi-trash"
          severity="secondary"
          text
          size="small"
          :disabled="items.length <= minItems"
          :aria-label="`Remove ${itemLabel.toLowerCase()} ${index + 1}`"
          :title="items.length <= minItems ? `A scenario needs at least ${minItems}` : undefined"
          @click="removeItem(index)"
        />
      </div>
      <SchemaField
        v-model="items[index]"
        :root="root"
        :node="itemNode"
        :path="joinPath(path, index)"
        name=""
        :required="true"
        :label="`${itemLabel} ${index + 1}`"
        :in-list="itemIsGroup"
      />
    </div>
    <Button
      :label="text.addLabel ?? `Add ${itemLabel.toLowerCase()}`"
      icon="pi pi-plus"
      severity="secondary"
      outlined
      size="small"
      :disabled="items.length >= maxItems"
      @click="addItem"
    />
  </fieldset>

  <!--
    Settings, such as the environment settings: rows of a name and a value. With named settings, the
    ones the format names come first, each as a field of its own, and the rows hold any others.
  -->
  <fieldset v-else-if="kind === 'settings' || kind === 'named-settings'" :id="id" class="group" tabindex="-1">
    <legend>{{ label }}<span v-if="!required" class="optional"> (optional)</span></legend>
    <p v-if="text.help" class="help">{{ text.help }}</p>
    <p v-for="(message, index) in messages" :key="index" class="problem">
      <span class="pi pi-exclamation-circle" aria-hidden="true" /> {{ message }}
    </p>
    <template v-if="kind === 'named-settings'">
      <SchemaField
        v-for="[fieldName, child] in shownFields"
        :key="fieldName"
        v-model="named[fieldName]"
        :root="root"
        :node="child"
        :path="joinPath(path, fieldName)"
        :name="fieldName"
        :required="requires(root, node, fieldName)"
      />
      <h3 class="others">Other settings</h3>
    </template>
    <p v-if="rows.length === 0" class="none">{{ kind === 'named-settings' ? 'None.' : 'None yet.' }}</p>
    <div v-for="(row, index) in rows" :key="index" class="setting">
      <div v-for="column in ['name', 'value'] as const" :key="column" class="field">
        <label :for="fieldId(settingPath(path, index, column))">
          {{ column === 'name' ? `Setting ${index + 1} name` : 'Value' }}
        </label>
        <InputText
          :id="fieldId(settingPath(path, index, column))"
          v-model="row[column]"
          :invalid="form.messagesFor(settingPath(path, index, column)).length > 0"
          @update:model-value="form.edited(settingPath(path, index, column))"
          @blur="form.visit(settingPath(path, index, column))"
        />
        <small v-for="(message, at) in form.messagesFor(settingPath(path, index, column))" :key="at" class="problem">
          <span class="pi pi-exclamation-circle" aria-hidden="true" /> {{ message }}
        </small>
      </div>
      <Button
        icon="pi pi-trash"
        severity="secondary"
        text
        rounded
        :aria-label="`Remove setting ${index + 1}`"
        class="remove-setting"
        @click="removeRow(index)"
      />
    </div>
    <Button
      :label="kind === 'named-settings' ? 'Add another setting' : (text.addLabel ?? 'Add setting')"
      icon="pi pi-plus"
      severity="secondary"
      outlined
      size="small"
      @click="addRow"
    />
  </fieldset>

  <!-- One field. -->
  <div v-else class="field">
    <label :for="id" :class="{ 'visually-hidden': inList }">
      {{ label }}<span v-if="!required" class="optional"> (optional)</span>
    </label>
    <Textarea
      v-if="kind === 'text' && text.multiline"
      :id="id"
      v-model="textValue"
      auto-resize
      rows="2"
      :placeholder="text.placeholder"
      :invalid="messages.length > 0"
      :aria-describedby="describedBy"
      @blur="form.visit(path)"
    />
    <InputText
      v-else-if="kind === 'text'"
      :id="id"
      v-model="textValue"
      :placeholder="text.placeholder"
      :invalid="messages.length > 0"
      :aria-describedby="describedBy"
      @blur="form.visit(path)"
    />
    <InputNumber
      v-else-if="kind === 'integer' || kind === 'number'"
      v-model="numberValue"
      :input-id="id"
      :use-grouping="false"
      :max-fraction-digits="kind === 'number' ? 10 : 0"
      :min="part?.minimum"
      :max="part?.maximum"
      :placeholder="text.placeholder"
      :invalid="messages.length > 0"
      :aria-describedby="describedBy"
      @blur="form.visit(path)"
    />
    <Select
      v-else-if="kind === 'choice'"
      v-model="choiceValue"
      :input-id="id"
      :options="choices"
      option-label="label"
      option-value="value"
      placeholder="Choose one"
      :show-clear="!required"
      :invalid="messages.length > 0"
      :aria-describedby="describedBy"
      @change="form.visit(path)"
      @blur="form.visit(path)"
    />
    <Checkbox
      v-else-if="kind === 'yes-no'"
      v-model="yesNoValue"
      :input-id="id"
      binary
      :aria-describedby="describedBy"
      @change="form.visit(path)"
    />
    <p v-else class="unsupported">
      This form can't fill this in yet<template v-if="!required">, so it's left out</template>. To save a
      scenario with it, use the <a :href="API_DOCS_URL" target="_blank" rel="noopener">API docs</a>.
    </p>
    <small v-if="text.help && kind !== 'unsupported'" :id="helpId" class="help">{{ text.help }}</small>
    <small v-for="(message, index) in messages" :id="index === 0 ? problemId : undefined" :key="index" class="problem">
      <span class="pi pi-exclamation-circle" aria-hidden="true" /> {{ message }}
    </small>
  </div>
</template>

<style scoped>
/* A group, list or settings: a frame around its fields. */
.group {
  margin: 0 0 1rem;
  padding: 0.5rem 1rem 0.75rem;
  max-width: 42rem;
  min-width: 0;
  border: 1px solid var(--p-content-border-color);
  border-radius: var(--p-content-border-radius);
}

legend {
  padding: 0 0.25rem;
  font-weight: 600;
}

/* One field: its label, input, help and problems, one under another. */
.field {
  display: flex;
  flex-direction: column;
  gap: 0.25rem;
  margin-bottom: 1rem;
  max-width: 40rem;
  min-width: 0;
}

label {
  font-weight: 500;
}

.optional,
.help,
.none,
.unsupported {
  color: var(--p-text-muted-color);
}

.optional {
  font-weight: 400;
}

.help,
.problem {
  font-size: 0.875rem;
}

.group > .help {
  margin: 0 0 0.75rem;
}

.none,
.unsupported {
  margin: 0.25rem 0 0.75rem;
}

/* A problem with the field, in the theme's red: darker in light mode so it's easy to read. */
.problem {
  display: flex;
  align-items: baseline;
  gap: 0.375rem;
  margin: 0;
  color: var(--p-red-600);
}

@media (prefers-color-scheme: dark) {
  .problem {
    color: var(--p-red-400);
  }
}

/* Each item of a list, under a line and its title. */
.item {
  margin-bottom: 0.5rem;
  padding-top: 0.5rem;
  border-top: 1px solid var(--p-content-border-color);
}

.item-title {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.5rem;
}

.item-title h3 {
  margin: 0.25rem 0 0.5rem;
  font-size: 1rem;
}

/* The heading over the rows of settings the format doesn't name. */
.others {
  margin: 0.25rem 0 0.5rem;
  font-size: 1rem;
}

/* A setting's name and value side by side, wrapping one under the other in narrow windows. */
.setting {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  gap: 0 0.75rem;
}

.setting .field {
  flex: 1 1 12rem;
  margin-bottom: 0.75rem;
}

/* Level with the inputs, below their labels. */
.remove-setting {
  margin-top: 1.5rem;
}

/* Kept for screen readers: an item's title already names the field. */
.visually-hidden {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip-path: inset(50%);
  white-space: nowrap;
}
</style>

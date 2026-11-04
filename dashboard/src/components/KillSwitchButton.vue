<script setup lang="ts">
// Kill switch (task 5.4.2): a Kill run button in the run detail page's title row, shown only
// while the run is pending or running. It opens a confirmation dialog that asks why the run is
// being stopped (and, optionally, who is stopping it) before sending the kill request.
//
// Usage: <KillSwitchButton :run="run" />
//
// The request goes through the run detail store (killRun), which reloads the run afterwards. The
// backend answers once the run is killed, so the button usually disappears; if another kill
// request is still stopping the run, the button shows "Kill requested…" until the run is next
// loaded. If the request fails, the dialog stays open with the API's message (5.4.3), and the run
// stays as it was.
import { computed, ref } from 'vue'
import { storeToRefs } from 'pinia'
import Button from 'primevue/button'
import Dialog from 'primevue/dialog'
import InputText from 'primevue/inputtext'
import Message from 'primevue/message'
import Textarea from 'primevue/textarea'

import type { RunDetail } from '@/api/types'
import { useRunDetailStore } from '@/stores/runDetail'

const props = defineProps<{ run: RunDetail }>()

const store = useRunDetailStore()
const { killing, killError, killRequested } = storeToRefs(store)

/** Only pending and running runs can be killed (the API answers 409 for any other status). */
const isActive = computed(() => props.run.status === 'pending' || props.run.status === 'running')

// Limits from the API's KillRequest schema.
const REASON_MAX = 500
const NAME_MAX = 100

/** Where the operator's name is remembered between visits, in this browser only. */
const NAME_STORAGE_KEY = 'ocmer.operatorName'

const dialogVisible = ref(false)
const reason = ref('')
const name = ref('')

/** Kill run stays disabled until there is a reason, and once the run is no longer active. */
const canKill = computed(() => reason.value.trim().length > 0 && !killing.value && isActive.value)

function openDialog() {
  killError.value = null
  reason.value = ''
  // Browser storage can be unavailable (for example in private windows); the field just starts empty.
  try {
    name.value = localStorage.getItem(NAME_STORAGE_KEY) ?? ''
  } catch {
    name.value = ''
  }
  dialogVisible.value = true
}

async function confirmKill() {
  if (!canKill.value) return
  const operator = name.value.trim()
  try {
    if (operator) localStorage.setItem(NAME_STORAGE_KEY, operator)
  } catch {
    // Not remembering the name is fine; the kill request still goes out.
  }
  // Without a name, the API records "operator". The name isn't verified (there are no user
  // accounts yet), so it is only what the operator typed.
  const accepted = await store.killRun(props.run.run_id, reason.value.trim(), operator || undefined)
  if (accepted) dialogVisible.value = false
}
</script>

<template>
  <!-- Stays mounted while the dialog is open, so a "run already finished" error (409) stays
       readable after the run reloads as finished and the button disappears. -->
  <div v-if="isActive || dialogVisible" class="kill-switch">
    <Button
      v-if="isActive"
      :label="killRequested ? 'Kill requested…' : 'Kill run'"
      icon="pi pi-power-off"
      severity="danger"
      :disabled="killRequested"
      @click="openDialog"
    />

    <Dialog
      v-model:visible="dialogVisible"
      modal
      :header="`Kill run ${run.run_id}?`"
      :closable="!killing"
      :style="{ width: '32rem', maxWidth: 'calc(100vw - 2rem)' }"
    >
      <p class="warning">
        This stops the run and tears down its environment (containers and network). It can't be
        undone.
      </p>

      <form class="fields" @submit.prevent="confirmKill">
        <label for="kill-reason">Reason <span class="required">(required)</span></label>
        <Textarea
          id="kill-reason"
          v-model="reason"
          :maxlength="REASON_MAX"
          rows="3"
          auto-resize
          autofocus
        />

        <label for="kill-name">Your name <span class="optional">(optional)</span></label>
        <InputText id="kill-name" v-model="name" :maxlength="NAME_MAX" placeholder="operator" />
      </form>

      <!-- The kill request failed (5.4.3): the API's reason, e.g. the run has already finished. -->
      <Message v-if="killError" severity="error" icon="pi pi-exclamation-circle" class="kill-error">
        {{ killError }}
      </Message>

      <template #footer>
        <Button label="Cancel" severity="secondary" text :disabled="killing" @click="dialogVisible = false" />
        <Button
          label="Kill run"
          icon="pi pi-power-off"
          severity="danger"
          :loading="killing"
          :disabled="!canKill"
          @click="confirmKill"
        />
      </template>
    </Dialog>
  </div>
</template>

<style scoped>
.warning {
  margin-top: 0;
}

.fields {
  display: flex;
  flex-direction: column;
  gap: 0.375rem;
}

.fields label:not(:first-child) {
  margin-top: 0.75rem;
}

.required,
.optional {
  color: var(--p-text-muted-color);
  font-size: 0.875rem;
}

.kill-error {
  margin-top: 1rem;
}
</style>

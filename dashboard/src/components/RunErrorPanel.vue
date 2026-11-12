<script setup lang="ts">
// Error reason panel (task 5.14.1), shown on the run detail page (5.3.4) under the header when
// the run ended as error: why the run couldn't be carried out, for example that its environment
// couldn't be started. For any other run it shows nothing.
//
// Usage: <RunErrorPanel :run="run" />
//
// The run pipeline saves the reason when it ends a run as error. An error run from before reasons
// were saved, or one finished without a reason, has none, and the panel says so.
import Message from 'primevue/message'

import type { RunDetail } from '@/api/types'

defineProps<{ run: RunDetail }>()
</script>

<template>
  <section v-if="run.status === 'error'" class="run-error">
    <h2>Why the run ended as error</h2>
    <Message v-if="run.error_reason" severity="error" icon="pi pi-exclamation-triangle" class="reason">
      {{ run.error_reason }}
    </Message>
    <p v-else class="none">No reason was recorded for this run.</p>
  </section>
</template>

<style scoped>
.run-error {
  margin-top: 2rem;
}

.run-error h2 {
  margin: 0 0 0.75rem;
  font-size: 1.25rem;
}

/* A reason can hold a long Docker command with no spaces, so let it break anywhere rather than
   overflow. */
.reason {
  overflow-wrap: anywhere;
}

.none {
  margin: 0;
  color: var(--p-text-muted-color);
}
</style>

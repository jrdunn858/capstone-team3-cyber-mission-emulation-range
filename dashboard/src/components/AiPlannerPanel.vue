<script setup lang="ts">
// AI planner panel (task 5.11.3), on the System page: whether the AI planner's Ollama service can be
// used, and whether the configured model is installed, from Epic 3's /api/ollama/status.
//
// Usage:
//   <AiPlannerPanel :status="ollamaStatus" :loading="ollamaLoading" :error="ollamaError"
//                   :unreachable="ollamaUnreachable" @retry="store.fetchOllamaStatus()" />
//
// The status loads separately from the rest of the page (see stores/system.ts), so Ollama being down
// or slow doesn't affect anything else. The page loads it; this component only shows it and reports
// Try again.
import { computed } from 'vue'
import Button from 'primevue/button'
import Tag from 'primevue/tag'

import type { OllamaStatus } from '@/api/types'

const props = defineProps<{
  /** The status, or null before it loads and after a failed load. */
  status: OllamaStatus | null
  /** True while the status is loading. */
  loading: boolean
  /** The API's message when the status couldn't be read, or null. */
  error: string | null
  /** True when the API couldn't connect to Ollama, rather than Ollama answering badly or too slowly. */
  unreachable: boolean
}>()

const emit = defineEmits<{
  /** Try again was clicked. */
  retry: []
}>()

// When Ollama can't be reached, the API answers with an error, not with connected: false.
const unavailable = computed(() => props.error !== null || props.status?.connected === false)
</script>

<template>
  <section class="status-panel">
    <h2>
      AI planner
      <span v-if="loading" class="pi pi-spin pi-spinner spinner" role="status" aria-label="Checking" />
    </h2>

    <template v-if="unavailable">
      <Tag value="Not available" severity="warn" />
      <p>{{ error ?? "Ollama isn't connected." }}</p>
      <!-- Not for a slow or invalid answer: Ollama is installed and running then, so this would mislead. -->
      <p v-if="unreachable">
        Install Ollama from
        <a href="https://ollama.com/download" target="_blank" rel="noopener">ollama.com/download</a>
        or start it, then try again. If it's already running, check
        <code class="setting">OCMER_OLLAMA_BASE_URL</code>.
      </p>
      <Button label="Try again" size="small" severity="secondary" :loading="loading" @click="emit('retry')" />
    </template>

    <template v-else-if="status?.model_available">
      <Tag value="Available" severity="success" />
      <p>Model {{ status.model }} is installed.</p>
    </template>

    <template v-else-if="status">
      <Tag value="Model missing" severity="warn" />
      <p>Ollama is running, but model {{ status.model }} isn't installed. To install it, run this where Ollama runs:</p>
      <code class="command">ollama pull {{ status.model }}</code>
    </template>

    <p v-else class="checking">Checking…</p>
  </section>
</template>

<style scoped>
/* Same look as the fields on the run detail page. */
.status-panel {
  padding: 1rem 1.25rem;
  background: var(--p-content-background);
  border: 1px solid var(--p-content-border-color);
  border-radius: var(--p-content-border-radius);
}

/* The spinner sits beside the heading while a refresh keeps the current values on screen. */
.status-panel h2 {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  margin: 0 0 0.75rem;
  font-size: 1rem;
}

.spinner {
  font-size: 0.875rem;
  color: var(--p-text-muted-color);
}

p {
  margin: 0.5rem 0;
}

.checking {
  margin: 0;
  color: var(--p-text-muted-color);
}

.command,
.setting {
  overflow-wrap: anywhere;
}
</style>

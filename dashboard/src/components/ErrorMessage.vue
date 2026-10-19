<script setup lang="ts">
// Error message with a Try again button, shown when data fails to load. Used by the runs list
// (5.2.5) and the run detail page (5.3.4), and next by the event log panel (5.3.7).
//
// Usage: <ErrorMessage :message="error" :loading="loading" @retry="store.fetchRuns()" />
//
// The page decides when to show it and what Try again reloads; this component only shows the
// message and reports the click. While loading is true, the button shows a spinner and can't be
// clicked again.
import Button from 'primevue/button'
import Message from 'primevue/message'

defineProps<{
  /** What went wrong, shown as the message text. */
  message: string
  /** True while the reload started by Try again is in progress. */
  loading?: boolean
}>()

const emit = defineEmits<{
  /** Try again was clicked. */
  retry: []
}>()
</script>

<template>
  <Message severity="error" icon="pi pi-exclamation-circle">
    <div class="error-content">
      <span>{{ message }}</span>
      <Button
        label="Try again"
        size="small"
        severity="secondary"
        :loading="loading"
        @click="emit('retry')"
      />
    </div>
  </Message>
</template>

<style scoped>
/* Error text on the left, Try again on the right (wrapping below it in narrow windows). */
.error-content {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.75rem 1rem;
}
</style>

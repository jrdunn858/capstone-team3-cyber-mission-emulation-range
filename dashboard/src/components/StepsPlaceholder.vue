<script setup lang="ts">
// Where a test case's steps and pass check will go (task 5.5.2), until 2.6.1 (SCRUM-251) adds them to
// the scenario format: a greyed-out area that says what's coming. It holds nothing and sends nothing.
// The New scenario page shows it in a test case only while the format's test case has just today's
// three fields, so once 2.6.1 adds some, the form draws them instead and this goes.
</script>

<template>
  <div class="steps-placeholder">
    <p class="title"><span class="pi pi-clock" aria-hidden="true" /> Steps and pass check</p>
    <p>
      Coming with 2.6.1 (SCRUM-251): the exact command this test case runs, and how to tell it passed, by
      its exit code or by text in its output. Until then, describe them in Action and Expected outcome.
    </p>
  </div>
</template>

<style scoped>
/* Greyed out, with a dashed edge, so it reads as something to come rather than a field to fill in. */
.steps-placeholder {
  margin: 0 0 1rem;
  padding: 0.5rem 0.75rem;
  max-width: 40rem;
  color: var(--p-text-muted-color);
  background: var(--p-content-hover-background);
  border: 1px dashed var(--p-content-border-color);
  border-radius: var(--p-content-border-radius);
  font-size: 0.875rem;
}

.steps-placeholder p {
  margin: 0.25rem 0;
}

.title {
  display: flex;
  align-items: center;
  gap: 0.375rem;
  font-weight: 600;
}
</style>

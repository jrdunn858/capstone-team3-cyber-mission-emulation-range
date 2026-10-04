<script setup lang="ts">
defineProps<{ runId: string }>()
</script>

<template>
  <h1>Run {{ runId }}</h1>
  <p>Test-case results, measurements and cleanup status for one run. Built in task 5.3.4.</p>
</template>

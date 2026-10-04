<script setup lang="ts">
defineProps<{ scenarioId: string }>()
</script>

<template>
  <h1>Review scenario {{ scenarioId }}</h1>
  <p>Approve or reject a scenario drafted by the AI planner. Built in task 5.5.3.</p>
</template>

<script setup lang="ts">
// Scenario review page: a placeholder until the approval page (5.5.3) is built. The API can't look a
// saved scenario up yet, so this can't say whether the ID in the URL exists.
import { API_DOCS_URL } from '@/help/lifecycle'

defineProps<{ scenarioId: string }>()
</script>

<template>
  <h1>Review a scenario</h1>
  <p>The page for approving or rejecting a scenario isn't built yet.</p>
  <p>
    For now, to decide on <code>{{ scenarioId }}</code>, use Approve a scenario's plan or Reject a
    scenario's plan in the <a :href="API_DOCS_URL" target="_blank" rel="noopener">API docs</a>.
  </p>
</template>

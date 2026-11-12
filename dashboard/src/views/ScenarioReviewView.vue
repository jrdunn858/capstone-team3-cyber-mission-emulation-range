<script setup lang="ts">
// Scenario review page: a placeholder until the approval page (5.5.3) is built. A scenario's page
// (5.5.6) offers Review while it waits for approval, and links here. This page doesn't look the
// scenario up, so it can't say whether the ID in the URL exists.
import { API_DOCS_URL } from '@/help/lifecycle'

defineProps<{ scenarioId: string }>()
</script>

<template>
  <RouterLink :to="{ name: 'scenario-detail', params: { scenarioId } }" class="back-link">
    <span class="pi pi-arrow-left" aria-hidden="true" /> Back to the scenario
  </RouterLink>
  <h1>Review a scenario</h1>
  <p>The page for approving or rejecting a scenario isn't built yet.</p>
  <p>
    For now, to decide on <code>{{ scenarioId }}</code>, use Approve a scenario's plan or Reject a
    scenario's plan in the <a :href="API_DOCS_URL" target="_blank" rel="noopener">API docs</a>.
  </p>
</template>

<style scoped>
.back-link {
  display: inline-flex;
  align-items: center;
  gap: 0.375rem;
}
</style>

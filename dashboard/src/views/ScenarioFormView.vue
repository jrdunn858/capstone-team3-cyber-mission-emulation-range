<script setup lang="ts">
// New scenario page: a placeholder until the Scenario Builder form (5.5.2) is built. Until then it
// says how to save a scenario another way, so the menu item isn't a dead end.
import { API_DOCS_URL } from '@/help/lifecycle'
</script>

<template>
  <h1>New scenario</h1>
  <p>The form for writing a scenario isn't built yet.</p>
  <p>
    For now, save a scenario in the
    <a :href="API_DOCS_URL" target="_blank" rel="noopener">API docs</a> (Save a scenario) or with
    <code>load_scenario.py --save</code>.
    <RouterLink :to="{ name: 'help' }">How OCMER works</RouterLink> shows the steps of a test and how far
    each one is supported.
  </p>
</template>

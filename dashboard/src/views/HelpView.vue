<script setup lang="ts">
// Help page (task 5.10.1): how OCMER works, as a simple test from the user's side. The diagram
// carries the page, and the text only supplements it. The steps and their statuses are in
// src/help/lifecycle.ts; when a step's status changes, update the "For now" note below too. The
// terms under the diagram are in src/help/terms.ts.
import HelpTerms from '@/components/HelpTerms.vue'
import LifecycleDiagram from '@/components/LifecycleDiagram.vue'
import { API_DOCS_URL, CHECKED_ON } from '@/help/lifecycle'

const README_SAMPLE_RUNS =
  'https://github.com/jrdunn858/capstone-team3-cyber-mission-emulation-range#sample-runs'
</script>

<template>
  <h1>How OCMER works</h1>
  <p class="intro">
    OCMER (Offensive Cyber Mission Emulation Range) tests offensive cyber tools safely: you
    describe a test, OCMER runs it against an isolated copy of the target, and you review what
    happened.
  </p>

  <p class="hint">
    Hover over or select any part of the diagram to see its place in the dashboard and the work
    left (with Jira tickets). Terms are defined below.
  </p>
  <LifecycleDiagram />

  <p class="note">
    <strong>For now:</strong> save a scenario in the
    <a :href="API_DOCS_URL" target="_blank" rel="noopener">API docs</a> (Save a scenario) or with
    <code>load_scenario.py --save</code>, which can also update a saved one. A scenario you save is
    already approved, so to try Approve or Reject, use the sample draft
    <code>scn-demo-draft</code>. Until step 3 is built, load the sample runs to see one run in each
    status and get that draft
    (<a :href="README_SAMPLE_RUNS" target="_blank" rel="noopener">Sample runs</a> in the README).
  </p>

  <HelpTerms />

  <p class="checked">Statuses and Jira tickets last checked: {{ CHECKED_ON }}</p>
</template>

<style scoped>
.intro {
  max-width: 48rem;
  color: var(--p-text-muted-color);
}

.hint {
  margin-bottom: 0;
  font-size: 0.875rem;
  color: var(--p-text-muted-color);
}

.note {
  max-width: 48rem;
  font-size: 0.875rem;
}

.checked {
  margin-top: 2rem;
  font-size: 0.75rem;
  color: var(--p-text-muted-color);
}
</style>

<script setup lang="ts">
// Help page (task 5.10.1): how OCMER works, as a simple test from the user's side. The diagram
// carries the page, and the text only supplements it. Under the diagram, "For now" says what doesn't
// work yet and what to do meanwhile; its lines come from the rows in src/help/lifecycle.ts, so they
// go when the rows do. The terms under it are in src/help/terms.ts.
import HelpTerms from '@/components/HelpTerms.vue'
import LifecycleDiagram from '@/components/LifecycleDiagram.vue'
import {
  API_DOCS_URL,
  CHECKED_ON,
  FOR_NOW,
  JIRA_KEYS,
  REPO_URL,
  codeSegments,
  jiraSearchUrl,
  workSource,
} from '@/help/lifecycle'

const README_SAMPLE_RUNS = `${REPO_URL}#sample-runs`
const ALL_TICKETS = jiraSearchUrl(JIRA_KEYS)
</script>

<template>
  <h1>How OCMER works</h1>
  <p class="intro">
    OCMER (Offensive Cyber Mission Emulation Range) tests offensive cyber tools safely: you
    describe a test, OCMER runs it on fresh, isolated targets, with your tool next to them if you
    name one, and you review what happened.
  </p>

  <p class="hint">
    Hover over or select any part of the diagram to see how it works in the dashboard and the work
    still to come (with Jira links). What doesn't work yet is under For now, and the words OCMER uses
    are explained under Terms.
  </p>
  <LifecycleDiagram />

  <section class="for-now" aria-labelledby="help-for-now">
    <h2 id="help-for-now">For now</h2>
    <dl>
      <div v-for="group in FOR_NOW" :key="group.part" class="group">
        <dt>{{ group.part }}</dt>
        <dd>
          <ul>
            <li v-for="item in group.items" :key="item.title">
              <template v-for="(segment, index) in codeSegments(item.forNow ?? '')" :key="index">
                <code v-if="segment.code">{{ segment.text }}</code>
                <template v-else>{{ segment.text }}</template>
              </template>
              <span class="source">({{ workSource(item) }})</span>
            </li>
          </ul>
        </dd>
      </div>
    </dl>
    <p class="note">
      To start a run, open a scenario on the
      <RouterLink :to="{ name: 'scenarios' }">Scenarios</RouterLink> page and select Run. Loading the
      sample runs still needs a command
      (<a :href="README_SAMPLE_RUNS" target="_blank" rel="noopener">Sample runs</a> in the README): they
      show a run in every status, including killed and error, and save <code>scn-demo-draft</code>, a
      draft to try Review on. For anything the dashboard has no page for yet, the
      <a :href="API_DOCS_URL" target="_blank" rel="noopener">API docs</a> page lets you do it from your
      browser.
    </p>
  </section>

  <HelpTerms />

  <p class="checked">
    Last checked against main and Jira: {{ CHECKED_ON }}.
    <a :href="ALL_TICKETS" target="_blank" rel="noopener">Open the tickets on this page in Jira</a>
  </p>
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

.for-now {
  max-width: 64rem;
  font-size: 0.875rem;
}

/* Same size as the Terms heading below. */
.for-now h2 {
  margin: 0 0 0.75rem;
  font-size: 1.25rem;
}

dl {
  margin: 0;
}

/* The part's name in a column on the left, its lines on the right. */
.group {
  display: grid;
  grid-template-columns: 11rem minmax(0, 1fr);
  gap: 0 1rem;
}

.group + .group {
  margin-top: 0.5rem;
}

dt {
  font-weight: 600;
}

dd {
  margin: 0;
}

ul {
  margin: 0;
  padding-left: 1rem;
}

li + li {
  margin-top: 0.25rem;
}

/* Where the line goes away: the task that removes it. */
.source {
  margin-left: 0.25rem;
  font-size: 0.8125rem;
  color: var(--p-text-muted-color);
}

.note {
  margin: 0.75rem 0 0;
  max-width: 48rem;
}

.checked {
  margin-top: 2rem;
  font-size: 0.75rem;
  color: var(--p-text-muted-color);
}

/* Narrow screens: the part's name above its lines. */
@media (max-width: 767px) {
  .group {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>

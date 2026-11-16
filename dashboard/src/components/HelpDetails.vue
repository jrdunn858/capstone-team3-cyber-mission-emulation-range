<script setup lang="ts">
// Details for one part of the Help page's diagram (task 5.10.1): how it works in the dashboard, and
// the work it still waits on, each with its Jira tickets, task number and Epic, and the pull request
// it's in review in. LifecycleDiagram shows it while the part is hovered over or selected. It holds
// links, so it isn't marked as a tooltip: the part points at it with aria-describedby, and Tab goes on
// from the part into its links.
//
// Usage: <HelpDetails :id="id" :details="step.details" />
import { jiraLabel, jiraUrl, pullRequestUrl, type PartDetails, type WorkItem } from '@/help/lifecycle'

defineProps<{ id: string; details: PartDetails }>()

/** A row's note up to its pull request's link, such as "5.5.2, Epic 5, in review in ". */
function noteStart(item: WorkItem): string {
  const parts = item.task ? [`${item.task}, Epic ${item.epic}`] : []
  if (item.pr) parts.push('in review in ')
  return parts.join(', ')
}
</script>

<template>
  <div :id="id" class="help-details">
    <div class="box">
      <p class="label">In the dashboard</p>
      <p>{{ details.dashboard }}</p>
      <p class="label">Work remaining</p>
      <ul v-if="details.remaining.length > 0">
        <li v-for="item in details.remaining" :key="item.title">
          <a v-if="item.jira.length > 0" :href="jiraUrl(item.jira)" target="_blank" rel="noopener" class="jira">{{ jiraLabel(item.jira) }}</a>
          <span v-else class="jira">No ticket yet</span>
          {{ item.title }}
          <template v-if="item.task || item.pr">({{ noteStart(item) }}<a v-if="item.pr" :href="pullRequestUrl(item.pr)" target="_blank" rel="noopener">PR {{ item.pr }}</a>)</template>
        </li>
      </ul>
      <p v-else>Nothing else planned.</p>
    </div>
  </div>
</template>

<style scoped>
/* The theme's popover look, so it matches PrimeVue's own overlays in light and dark mode. */
.box {
  padding: 0.75rem 1rem;
  font-size: 0.8125rem;
  line-height: 1.45;
  text-align: left;
  color: var(--p-overlay-popover-color);
  background: var(--p-overlay-popover-background);
  border: 1px solid var(--p-overlay-popover-border-color);
  border-radius: var(--p-overlay-popover-border-radius);
  box-shadow: var(--p-overlay-popover-shadow);
}

p {
  margin: 0 0 0.5rem;
}

.label {
  margin-bottom: 0.15rem;
  font-weight: 600;
  color: var(--p-text-muted-color);
}

ul {
  margin: 0;
  padding-left: 1rem;
}

li + li {
  margin-top: 0.25rem;
}

.jira {
  font-weight: 600;
  white-space: nowrap;
}
</style>

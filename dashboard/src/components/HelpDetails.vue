<script setup lang="ts">
// Details for one part of the Help page's diagram (task 5.10.1): how it fits into the dashboard,
// and the work left, with its Jira tickets, Epics and sprints. LifecycleDiagram shows it while the
// part is hovered over or selected.
//
// Usage: <HelpDetails :id="id" :details="step.details" />
import type { PartDetails } from '@/help/lifecycle'

defineProps<{ id: string; details: PartDetails }>()
</script>

<template>
  <div :id="id" class="help-details" role="tooltip">
    <div class="box">
      <p class="label">In the dashboard</p>
      <p>{{ details.dashboard }}</p>
      <p class="label">Work remaining</p>
      <ul>
        <li v-for="item in details.remaining" :key="item.title">
          <span class="jira">{{ item.jira ?? 'No ticket yet' }}</span>
          {{ item.title }}<template v-if="item.detail"> ({{ item.detail }})</template>
        </li>
      </ul>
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

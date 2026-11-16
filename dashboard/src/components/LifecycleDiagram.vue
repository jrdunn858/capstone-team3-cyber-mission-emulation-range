<script setup lang="ts">
// Diagram of a simple test on the Help page (task 5.10.1): five steps joined by arrows, with the
// repeat loop over steps 3 to 5 and the stop bar under them. Each part shows how far the dashboard
// supports it (worked out by statusOf), and a part with a page in the dashboard links to it.
// Hovering over a part, or selecting it with the keyboard or a tap, shows how it works in the
// dashboard and the work left (HelpDetails). The content is in src/help/lifecycle.ts.
//
// Usage: <LifecycleDiagram />
//
// On a narrow screen the steps stack top to bottom, the two bars follow step 5, and the details
// open inside the part instead of over the page.
import Message from 'primevue/message'
import Tag, { type TagProps } from 'primevue/tag'

import HelpDetails from '@/components/HelpDetails.vue'
import { REPEAT, STATUS_LABELS, STEPS, STOP, statusOf, type HelpStatus } from '@/help/lifecycle'

// The theme's green, blue, orange and gray.
const SEVERITY: Record<HelpStatus, TagProps['severity']> = {
  available: 'success',
  'partly-available': 'info',
  'not-in-dashboard': 'warn',
  pending: 'secondary',
}

// The content doesn't change while the page is open, so the statuses are worked out once.
const stepStatuses = STEPS.map(statusOf)
const repeatStatus = statusOf(REPEAT)
const stopStatus = statusOf(STOP)

/** Which side of a step its details line up with, so they stay on the screen. */
function detailsSide(index: number): string {
  if (index < 2) return 'start'
  if (index > 2) return 'end'
  return 'center'
}
</script>

<template>
  <div class="diagram">
    <ol class="steps">
      <li
        v-for="(step, index) in STEPS"
        :key="step.title"
        class="part step"
        :class="{ 'has-page': step.link }"
        tabindex="0"
        :aria-describedby="`help-step-${index + 1}`"
      >
        <span class="pi pi-info-circle more" aria-hidden="true" />
        <span class="number" aria-hidden="true">{{ index + 1 }}</span>
        <span :class="step.icon" class="icon" aria-hidden="true" />
        <span class="title">{{ step.title }}</span>
        <span class="caption">{{ step.caption }}</span>
        <Tag :value="STATUS_LABELS[stepStatuses[index]!]" :severity="SEVERITY[stepStatuses[index]!]" class="status" />
        <RouterLink v-if="step.link" :to="step.link.to">{{ step.link.label }}</RouterLink>
        <span v-if="index < STEPS.length - 1" class="arrow pi pi-arrow-right" aria-hidden="true" />
        <HelpDetails :id="`help-step-${index + 1}`" :details="step.details" :class="detailsSide(index)" />
      </li>
    </ol>

    <!-- Over steps 3 to 5 on a wide screen: once a run is done, the test plan can run again and
         the two runs be compared. -->
    <div class="bar-row repeat-row">
      <div class="part bar repeat" tabindex="0" aria-describedby="help-repeat">
        <span><span class="pi pi-replay" aria-hidden="true" /> {{ REPEAT.text }}</span>
        <span class="bar-end">
          <Tag :value="STATUS_LABELS[repeatStatus]" :severity="SEVERITY[repeatStatus]" />
          <RouterLink v-if="REPEAT.link" :to="REPEAT.link.to">{{ REPEAT.link.label }}</RouterLink>
        </span>
        <HelpDetails id="help-repeat" :details="REPEAT.details" class="end" />
      </div>
    </div>

    <!-- Under steps 3 to 5: the kill switch works from the moment a run starts. -->
    <div class="bar-row">
      <div class="part bar" tabindex="0" aria-describedby="help-stop">
        <Message severity="error" icon="pi pi-power-off" class="stop-message">
          <span class="stop">
            <span>{{ STOP.text }}</span>
            <span class="bar-end">
              <Tag :value="STATUS_LABELS[stopStatus]" :severity="SEVERITY[stopStatus]" />
              <RouterLink v-if="STOP.link" :to="STOP.link.to">{{ STOP.link.label }}</RouterLink>
            </span>
          </span>
        </Message>
        <HelpDetails id="help-stop" :details="STOP.details" class="end" />
      </div>
    </div>
  </div>
</template>

<style scoped>
/* The steps and the bars share one column layout, so the bars line up with steps 3 to 5. */
.diagram {
  --columns: repeat(5, minmax(0, 1fr));
  --gap: 2rem;
  display: flex;
  flex-direction: column;
  gap: 0.75rem;
  margin: 1.5rem 0;
}

.steps {
  display: grid;
  grid-template-columns: var(--columns);
  gap: var(--gap);
  margin: 0;
  padding: 0;
  list-style: none;
}

/* Same look as the panels on the run detail page. */
.step {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 0.4rem;
  padding: 1rem 0.75rem;
  text-align: center;
  background: var(--p-content-background);
  border: 1px solid var(--p-content-border-color);
  border-radius: var(--p-content-border-radius);
}

/* A step you can go to in the dashboard. */
.step.has-page {
  border-color: var(--p-primary-color);
}

/* Each part of the diagram opens its details when hovered over or selected. */
.part {
  position: relative;
  cursor: default;
}

.part:focus-visible {
  outline: 2px solid var(--p-primary-color);
  outline-offset: 2px;
}

/* Shows that the step has details. */
.more {
  position: absolute;
  top: 0.6rem;
  right: 0.6rem;
  font-size: 0.875rem;
  color: var(--p-text-muted-color);
}

.number {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 1.5rem;
  height: 1.5rem;
  font-size: 0.75rem;
  font-weight: 600;
  border-radius: 50%;
  color: var(--p-text-muted-color);
  border: 1px solid var(--p-content-border-color);
}

.icon {
  font-size: 1.5rem;
  color: var(--p-primary-color);
}

.title {
  font-weight: 600;
}

.caption {
  font-size: 0.875rem;
  color: var(--p-text-muted-color);
}

/* The status sits at the bottom of every card, so they line up across the row. */
.status {
  margin-top: auto;
}

/* In the gap to the right of the card, pointing at the next step. */
.arrow {
  position: absolute;
  top: 50%;
  right: calc(var(--gap) / -2);
  transform: translate(50%, -50%);
  color: var(--p-text-muted-color);
}

.bar-row {
  display: grid;
  grid-template-columns: var(--columns);
  column-gap: var(--gap);
}

.bar {
  grid-column: 3 / -1;
}

/* On a wide screen the repeat loop is drawn over steps 3 to 5, as an open bracket. */
.repeat-row {
  order: -1;
}

.repeat {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 0.75rem;
  padding: 0.5rem 0.75rem;
  font-size: 0.875rem;
  color: var(--p-text-muted-color);
  /* The muted text color, so the bracket stands out more than the cards' borders. */
  border: 1px dashed var(--p-text-muted-color);
  border-bottom: none;
  border-radius: var(--p-content-border-radius) var(--p-content-border-radius) 0 0;
}

.stop-message {
  margin: 0;
}

.stop {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: center;
  gap: 0.75rem;
}

/* A bar's status and its link, kept together at the right. */
.bar-end {
  display: inline-flex;
  align-items: center;
  gap: 0.75rem;
}

/* The details float under their part. The space above the box is part of the details, so the
   pointer can move onto them without closing them. */
.help-details {
  display: none;
  position: absolute;
  top: 100%;
  z-index: 10;
  width: min(24rem, 85vw);
  padding-top: 0.5rem;
}

.help-details.start {
  left: 0;
}

.help-details.center {
  left: 50%;
  transform: translateX(-50%);
}

.help-details.end {
  right: 0;
}

.part:focus-within > .help-details {
  display: block;
}

/* Only on devices that can hover; on a touch screen a tap selects the part instead. */
@media (hover: hover) {
  .part:hover > .help-details {
    display: block;
  }
}

/* Narrow screens: one column, arrows pointing down, the bars after step 5, and the details opening
   inside the part. */
@media (max-width: 767px) {
  .diagram {
    --columns: minmax(0, 1fr);
  }

  .arrow {
    top: auto;
    right: auto;
    bottom: calc(var(--gap) / -2);
    left: 50%;
    transform: translate(-50%, 50%) rotate(90deg);
  }

  .bar {
    grid-column: 1 / -1;
  }

  .repeat-row {
    order: 0;
  }

  .repeat {
    flex-wrap: wrap;
    border-bottom: 1px dashed var(--p-text-muted-color);
    border-radius: var(--p-content-border-radius);
  }

  .help-details,
  .help-details.center {
    position: static;
    width: 100%;
    transform: none;
  }
}
</style>

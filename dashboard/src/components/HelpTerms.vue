<script setup lang="ts">
// Terms section of the Help page (task 5.10.1): a small diagram of how a scenario, a test plan, a
// run and a range relate, then the terms the page and the dashboard use, in three groups, each with
// an example from OCMER itself. The content is in src/help/terms.ts.
//
// Usage: <HelpTerms />
import { RELATION_BOXES, RELATION_LINKS, RELATION_SUMMARY, TERM_GROUPS } from '@/help/terms'

/** The arrow after each box but the last. The last one points back, from Target template to Range. */
function arrowIcon(index: number): string {
  return index === RELATION_LINKS.length - 1 ? 'pi pi-arrow-left' : 'pi pi-arrow-right'
}
</script>

<template>
  <section class="terms" aria-labelledby="help-terms">
    <h2 id="help-terms">Terms</h2>

    <div class="relation">
      <template v-for="(box, index) in RELATION_BOXES" :key="box.term">
        <div class="box">
          <span :class="box.icon" class="icon" aria-hidden="true" />
          <span class="term">{{ box.term }}</span>
          <span class="caption">{{ box.caption }}</span>
        </div>
        <div v-if="index < RELATION_LINKS.length" class="link" aria-hidden="true">
          <span class="link-label">{{ RELATION_LINKS[index] }}</span>
          <span :class="arrowIcon(index)" class="link-arrow" />
        </div>
      </template>
    </div>
    <p class="summary">{{ RELATION_SUMMARY }}</p>

    <div class="groups">
      <div v-for="group in TERM_GROUPS" :key="group.title" class="group">
        <h3>{{ group.title }}</h3>
        <dl>
          <div v-for="item in group.terms" :key="item.term">
            <dt>{{ item.term }}</dt>
            <dd>{{ item.definition }}</dd>
            <dd class="example"><span class="example-label">Example:</span> {{ item.example }}</dd>
          </div>
        </dl>
      </div>
    </div>
  </section>
</template>

<style scoped>
.terms {
  margin-top: 2rem;
}

.terms h2 {
  margin: 0 0 1rem;
  font-size: 1.25rem;
}

/* Boxes and labeled arrows in one row, the same look as the lifecycle diagram's cards. */
.relation {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr) auto) minmax(0, 1fr);
  align-items: center;
  gap: 0.5rem;
}

/* Every box is as tall as the tallest, while the arrows stay centered between them. */
.box {
  align-self: stretch;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 0.25rem;
  padding: 0.75rem;
  text-align: center;
  background: var(--p-content-background);
  border: 1px solid var(--p-content-border-color);
  border-radius: var(--p-content-border-radius);
}

.icon {
  font-size: 1.25rem;
  color: var(--p-primary-color);
}

.term {
  font-weight: 600;
}

.caption {
  font-size: 0.875rem;
  color: var(--p-text-muted-color);
}

.link {
  display: flex;
  flex-direction: column;
  align-items: center;
  max-width: 6rem;
  font-size: 0.75rem;
  text-align: center;
  color: var(--p-text-muted-color);
}

.summary {
  margin: 0.75rem 0 1.5rem;
  font-size: 0.875rem;
  color: var(--p-text-muted-color);
}

.groups {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(16rem, 1fr));
  gap: 1rem 2rem;
}

.group h3 {
  margin: 0 0 0.5rem;
  font-size: 1rem;
}

dl {
  margin: 0;
}

dl > div + div {
  margin-top: 0.6rem;
}

dt {
  font-weight: 600;
}

dd {
  margin: 0.1rem 0 0;
  font-size: 0.875rem;
  color: var(--p-text-muted-color);
}

/* Set off from the definition with a left rule, like a quotation. */
.example {
  margin-top: 0.3rem;
  padding-left: 0.6rem;
  font-size: 0.8125rem;
  border-left: 2px solid var(--p-content-border-color);
  overflow-wrap: anywhere;
}

.example-label {
  font-weight: 600;
}

/* Below 1024px five boxes in a row get too thin, so they stack, with the arrows turned to point down
   (and up, for the last). */
@media (max-width: 1023px) {
  .relation {
    grid-template-columns: minmax(0, 1fr);
    justify-items: center;
  }

  .box {
    width: 100%;
    max-width: 24rem;
  }

  .link {
    flex-direction: row;
    gap: 0.5rem;
    max-width: none;
  }

  .link-arrow {
    transform: rotate(90deg);
  }
}
</style>

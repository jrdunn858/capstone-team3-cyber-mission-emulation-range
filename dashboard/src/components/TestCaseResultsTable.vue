<script setup lang="ts">
// Test case results table (task 5.3.5), shown on the run detail page (5.3.4) under the header.
// One row per test case in the run's scenario, in scenario order: what it does, what was
// expected, what was observed, whether it passed and how long it took. A summary line above the
// table counts the results, so failures stand out before reading the rows.
//
// Usage: <TestCaseResultsTable :test-cases="run.test_cases" />. A draft's review page shows its trial's
// results with it too (3.7), under a title of its own: <TestCaseResultsTable :test-cases="..." title="..." />.
import { computed } from 'vue'
import Column from 'primevue/column'
import DataTable from 'primevue/datatable'
import Tag from 'primevue/tag'

import type { TestCaseOutcome, TestCaseResult } from '@/api/types'
import { EMPTY, formatDuration } from '@/utils/format'
import { resultLabel } from '@/utils/results'

const props = withDefaults(
  defineProps<{
    testCases: TestCaseResult[]
    /** The heading above the table. */
    title?: string
  }>(),
  { title: 'Test case results' },
)

// The order and wording of the counts in the summary line.
const SUMMARY_WORDS: [TestCaseOutcome, string][] = [
  ['pass', 'passed'],
  ['fail', 'failed'],
  ['error', 'errored'],
  ['not_run', 'not run'],
  ['pending', 'pending'],
]

/** For example "5 test cases: 3 passed, 2 failed". Results with a count of zero are left out. */
const summary = computed(() => {
  const total = props.testCases.length
  const counts = SUMMARY_WORDS.flatMap(([result, word]) => {
    const count = props.testCases.filter((testCase) => testCase.result === result).length
    return count > 0 ? [`${count} ${word}`] : []
  })
  const noun = total === 1 ? 'test case' : 'test cases'
  return counts.length > 0 ? `${total} ${noun}: ${counts.join(', ')}` : `${total} ${noun}`
})
</script>

<template>
  <section class="results">
    <div class="heading">
      <h2>{{ title }}</h2>
      <span class="summary">{{ summary }}</span>
    </div>

    <!-- Rows stay in scenario order, which is the order the test cases run in, so there is no
         sorting. Action and outcomes wrap; the short columns stay on one line. -->
    <DataTable :value="testCases" data-key="test_case_id">
      <Column field="test_case_id" header="ID">
        <template #body="{ data }: { data: TestCaseResult }">
          <span class="nowrap">{{ data.test_case_id }}</span>
        </template>
      </Column>
      <Column field="action" header="Action" />
      <Column field="expected_outcome" header="Expected outcome" />
      <Column field="actual_outcome" header="Actual outcome" class="outcome-column">
        <!-- Null until the test case has run. A run's own (2.6.3) has a few lines per step: the command,
             how it ended and the end of its output, so the line breaks are kept. -->
        <template #body="{ data }: { data: TestCaseResult }">
          <span class="outcome">{{ data.actual_outcome ?? EMPTY }}</span>
        </template>
      </Column>
      <Column field="result" header="Result">
        <template #body="{ data }: { data: TestCaseResult }">
          <Tag
            :value="resultLabel(data.result).label"
            :severity="resultLabel(data.result).severity"
            class="nowrap"
          />
        </template>
      </Column>
      <Column field="duration_seconds" header="Duration">
        <template #body="{ data }: { data: TestCaseResult }">
          <span class="nowrap">{{ formatDuration(data.duration_seconds) }}</span>
        </template>
      </Column>

      <!-- Scenarios need at least one test case, so this is only a fallback. -->
      <template #empty>This run has no test cases.</template>
    </DataTable>
  </section>
</template>

<style scoped>
.results {
  margin-top: 2rem;
}

/* Heading on the left, summary next to it (below it in narrow windows). */
.heading {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 0.25rem 1rem;
  margin-bottom: 0.75rem;
}

.heading h2 {
  margin: 0;
  font-size: 1.25rem;
}

.summary {
  color: var(--p-text-muted-color);
}

.nowrap {
  white-space: nowrap;
}

/* What was observed, line by line as recorded; long commands and output wrap anywhere. */
.outcome {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

/* The observed outcome is the longest text in a row, so its column gets the most room. */
:deep(.outcome-column) {
  min-width: 16rem;
  width: 40%;
}
</style>

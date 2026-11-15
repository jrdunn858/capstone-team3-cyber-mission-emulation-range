<script setup lang="ts">
// Review page for a scenario waiting for approval (task 5.5.3): the AI draft in full, as a run of it
// would use it, with Approve and Reject. A scenario's page (5.5.6) offers Review, which opens this
// page, while the scenario waits for approval.
//
// Approve takes one click. Reject opens a dialog that asks why, since a rejection needs a reason.
// Both record the name in Your name, which starts as the name last used in this browser (the kill
// switch's too); left empty, the API records "operator". Either decision is final: the API records
// who decided, when and why, and logs it (5.5.1). Once it's recorded, the scenario's page opens with
// the decision on it, and with Run if it was approved (5.5.4).
//
// The scenario comes from the scenario detail store, which the scenario's page uses too, so the
// decision is already there when that page opens. A scenario that isn't waiting for approval, for
// example because someone else has just decided it, shows its decision instead of the buttons. While
// it loads, if loading fails, or if no saved scenario has this ID, the page shows a loading, error
// or "not found" state, as the scenario's page does.
import { computed, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { storeToRefs } from 'pinia'
import Button from 'primevue/button'
import Dialog from 'primevue/dialog'
import InputText from 'primevue/inputtext'
import Message from 'primevue/message'
import ProgressSpinner from 'primevue/progressspinner'
import Textarea from 'primevue/textarea'

import ApprovalBadge from '@/components/ApprovalBadge.vue'
import ErrorMessage from '@/components/ErrorMessage.vue'
import ScenarioContents from '@/components/ScenarioContents.vue'
import { useScenarioDetailStore } from '@/stores/scenarioDetail'
import { OPERATOR_NAME_MAX, rememberOperatorName, rememberedOperatorName } from '@/utils/operatorName'

// The scenario ID from the URL (/scenarios/:scenarioId/review), passed in by the router.
const props = defineProps<{ scenarioId: string }>()

const store = useScenarioDetailStore()
// storeToRefs keeps the state reactive when it is pulled out of the store.
const { detail, loading, error, notFound, deciding, decisionError } = storeToRefs(store)
const router = useRouter()

/** The longest reason the API's RejectRequest schema accepts. */
const REASON_MAX = 500

/** Who is deciding, as typed. Starts as the name last used in this browser. */
const name = ref(rememberedOperatorName())

/** Whether the Reject dialog is open, and the reason typed in it. */
const rejectVisible = ref(false)
const reason = ref('')

/** Approve and Reject are offered only while the scenario is waiting for a decision. */
const waiting = computed(() => detail.value?.approval.approval_status === 'pending_approval')

/** The dialog's Reject stays disabled until there is a reason, and while a decision is being sent. */
const canReject = computed(() => reason.value.trim().length > 0 && !deciding.value)

// Load when the page opens and whenever the scenario ID in the URL changes, as the scenario's page
// does. If that page has just loaded this scenario, it shows at once while it's loaded again.
watch(() => props.scenarioId, (scenarioId) => store.fetchScenario(scenarioId), { immediate: true })

/** Approve the scenario, so it can be run. One click: there's nothing more to ask. */
function approve() {
  return decide(() => store.approve(props.scenarioId, decidedBy()))
}

function openReject() {
  decisionError.value = null
  reason.value = ''
  rejectVisible.value = true
}

/** Reject the scenario with the reason typed in the dialog, so it can never be run. */
function reject() {
  if (!canReject.value) return
  return decide(() => store.reject(props.scenarioId, reason.value.trim(), decidedBy()))
}

/**
 * The name to record, remembered for next time. Without one, the API records "operator". The name
 * isn't verified (there are no user accounts yet), so it is only what the operator typed.
 */
function decidedBy(): string | undefined {
  const operator = name.value.trim()
  rememberOperatorName(operator)
  return operator || undefined
}

/**
 * Send a decision. Once it's recorded, open the scenario's page, which shows it. If it failed, the
 * store holds the API's message: the dialog shows it when Reject failed, and the page otherwise.
 */
async function decide(send: () => Promise<boolean>) {
  const scenarioId = props.scenarioId
  const recorded = await send()
  if (!recorded) {
    // Decided by someone else first, or deleted: there's nothing left to decide, so the dialog
    // closes and the page shows why.
    if (!waiting.value) rejectVisible.value = false
    return
  }
  rejectVisible.value = false
  // Stay put if the operator has gone to another page in the meantime.
  const here = router.currentRoute.value
  if (here.name !== 'scenario-review' || here.params.scenarioId !== scenarioId) return
  // Go back to the scenario's page if that's where the operator came from, so Back from there
  // leaves the scenario rather than reopening this page. Otherwise open it in this page's place.
  const scenarioPage = router.resolve({ name: 'scenario-detail', params: { scenarioId } }).fullPath
  if (router.options.history.state.back === scenarioPage) router.back()
  else await router.replace(scenarioPage)
}
</script>

<template>
  <!-- Back to the scenario, or to the list when there's no such scenario. -->
  <RouterLink v-if="notFound" :to="{ name: 'scenarios' }" class="back-link">
    <span class="pi pi-arrow-left" aria-hidden="true" /> All scenarios
  </RouterLink>
  <RouterLink v-else :to="{ name: 'scenario-detail', params: { scenarioId } }" class="back-link">
    <span class="pi pi-arrow-left" aria-hidden="true" /> Back to the scenario
  </RouterLink>

  <!-- Not found: the API says no saved scenario has this ID, for example because it was deleted. -->
  <template v-if="notFound">
    <h1>Scenario not found</h1>
    <p>There is no saved scenario with the ID <strong>{{ scenarioId }}</strong>.</p>
  </template>

  <!-- Error: the scenario couldn't be loaded. Try again reloads it. -->
  <template v-else-if="error">
    <h1>Review {{ scenarioId }}</h1>
    <ErrorMessage :message="error" :loading="loading" @retry="store.fetchScenario(scenarioId)" />
  </template>

  <!-- Loading: the scenario hasn't arrived yet. -->
  <div v-else-if="!detail" class="loading">
    <ProgressSpinner stroke-width="4" aria-label="Loading scenario" class="spinner" />
  </div>

  <template v-else>
    <div class="title-row">
      <h1>Review {{ detail.scenario.scenario_name }}</h1>
      <ApprovalBadge :status="detail.approval.approval_status" />
    </div>

    <!-- Waiting for a decision: everything a run of it would use, then Approve and Reject. -->
    <template v-if="waiting">
      <p class="intro">
        An AI draft waiting for a person to decide. Approve it and it can be run. Reject it and it never
        can. Either decision is final.
      </p>
      <ScenarioContents :detail="detail" :show-decision="false" />

      <section class="decision" aria-labelledby="decision-heading">
        <h2 id="decision-heading">Your decision</h2>
        <!-- Why Approve failed, in the API's words. Reject's failures show in its dialog. -->
        <Message v-if="decisionError && !rejectVisible" severity="error" icon="pi pi-exclamation-circle" class="wrap">
          Your decision wasn't recorded. {{ decisionError }}
        </Message>
        <div class="decision-row">
          <div class="name-field">
            <label for="decided-by">Your name <span class="optional">(optional)</span></label>
            <InputText id="decided-by" v-model="name" :maxlength="OPERATOR_NAME_MAX" placeholder="operator" />
          </div>
          <div class="buttons">
            <Button
              label="Reject"
              icon="pi pi-times"
              severity="danger"
              outlined
              :disabled="deciding"
              @click="openReject"
            />
            <!-- Busy until the decision is recorded, so a second click can't send it twice. -->
            <Button
              label="Approve"
              icon="pi pi-check"
              severity="success"
              :loading="deciding && !rejectVisible"
              :disabled="deciding"
              @click="approve"
            />
          </div>
        </div>
      </section>

      <Dialog
        v-model:visible="rejectVisible"
        modal
        :header="`Reject ${detail.scenario.scenario_name}?`"
        :closable="!deciding"
        :style="{ width: '32rem', maxWidth: 'calc(100vw - 2rem)' }"
      >
        <p class="warning">It can never be run, and the decision can't be changed.</p>

        <form class="fields" @submit.prevent="reject">
          <label for="reject-reason">Reason <span class="required">(required)</span></label>
          <Textarea id="reject-reason" v-model="reason" :maxlength="REASON_MAX" rows="3" auto-resize autofocus />
        </form>

        <!-- The rejection failed, e.g. the database couldn't be reached: the dialog stays open. -->
        <Message v-if="decisionError" severity="error" icon="pi pi-exclamation-circle" class="dialog-error wrap">
          Your decision wasn't recorded. {{ decisionError }}
        </Message>

        <template #footer>
          <Button label="Cancel" severity="secondary" text :disabled="deciding" @click="rejectVisible = false" />
          <Button
            label="Reject"
            icon="pi pi-times"
            severity="danger"
            :loading="deciding"
            :disabled="!canReject"
            @click="reject"
          />
        </template>
      </Dialog>
    </template>

    <!-- Already decided: before this page opened, or by someone else while it was open. -->
    <template v-else>
      <Message v-if="decisionError" severity="warn" icon="pi pi-exclamation-triangle" class="outdated wrap">
        Your decision wasn't recorded. {{ decisionError }}
      </Message>
      <p class="intro">
        This scenario was already {{ detail.approval.approval_status === 'rejected' ? 'rejected' : 'approved' }},
        so there's nothing to review.
      </p>
      <ScenarioContents :detail="detail" />
    </template>
  </template>
</template>

<style scoped>
.back-link {
  display: inline-flex;
  align-items: center;
  gap: 0.375rem;
}

.title-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.75rem;
}

.intro {
  margin: 0.5rem 0;
}

/* Approve and Reject come after everything they decide on, in a panel styled like the fields. */
.decision {
  display: flex;
  flex-direction: column;
  gap: 0.75rem;
  margin-top: 1.5rem;
  padding: 1rem 1.25rem;
  background: var(--p-content-background);
  border: 1px solid var(--p-content-border-color);
  border-radius: var(--p-content-border-radius);
}

.decision h2 {
  margin: 0;
  font-size: 1.125rem;
}

.decision-row {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  gap: 0.75rem 1rem;
}

.name-field,
.fields {
  display: flex;
  flex-direction: column;
  gap: 0.375rem;
}

/* Approve at the far right, after Reject. */
.buttons {
  display: flex;
  flex-wrap: wrap;
  gap: 0.5rem;
  margin-left: auto;
}

.optional,
.required {
  color: var(--p-text-muted-color);
  font-size: 0.875rem;
}

.warning {
  margin-top: 0;
}

.dialog-error {
  margin-top: 1rem;
}

.outdated {
  margin-top: 0.5rem;
}

.wrap {
  overflow-wrap: anywhere;
}

.loading {
  display: flex;
  justify-content: center;
  padding: 3rem 0;
}

.spinner {
  width: 2.5rem;
  height: 2.5rem;
}
</style>

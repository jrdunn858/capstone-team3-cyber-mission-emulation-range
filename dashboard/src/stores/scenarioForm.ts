// Scenario form store (task 5.5.2).
//
// Holds the New scenario form: the scenario format it's drawn from (GET /api/scenarios/schema), the
// examples it can start from (GET /api/scenarios/examples), what the operator has typed, which fields
// they've been in, the problems found, and the save (POST /api/scenarios). The page and its fields
// show and change the state below; they never call the API client themselves.
//
// Starting from an example fills the form with it, with its ID and name left empty for the
// operator's own, since a saved scenario may already have them.
//
// Draft with AI has the AI planner draft a scenario for one of the goals its templates support
// (POST /api/scenarios/drafts), which is saved waiting for approval, so it never goes through the
// form's own save, which approves. What's typed in the form isn't touched by it.
//
// The format's rules are checked here as the operator types (utils/scenarioFormat.ts), with three of
// the backend's own: test case IDs differ, the scenario ID isn't saved already, and no other scenario
// has the name. A field shows its problems once the operator has been in it and left it, or once they
// ask to see them all. Save sends the scenario only when there are none. Whatever the backend still
// finds, such as a target template it doesn't have, comes back in its 422 and is shown under its
// field, until that field changes.
//
// What's typed stays here when the operator goes to another page and comes back, until it's saved.
// Reloading the page starts a new form.
//
//   Pages  ->  this store  ->  API client (src/api/client.ts)  ->  backend API or mock data

import { defineStore } from 'pinia'
import { computed, ref } from 'vue'

import {
  ApiError,
  draftScenario,
  getScenarioSchema,
  listExampleScenarios,
  listScenarios,
  saveScenario,
} from '@/api/client'
import type { DraftMode, ExampleScenario, FieldError, ScenarioSchema } from '@/api/types'
import {
  checkValue,
  emptyValue,
  joinPath,
  locate,
  repeatedTestCaseIds,
  sentValue,
  settingProblems,
  toFormValue,
} from '@/utils/scenarioFormat'

/** A problem with the form, with the field it's shown under (see locate), or null to show it above Save. */
export interface FormProblem {
  field: string | null
  message: string
  type: string
}

export const useScenarioFormStore = defineStore('scenarioForm', () => {
  /** The scenario format the form is drawn from; null until it loads. */
  const schema = ref<ScenarioSchema | null>(null)

  /** True while the format is loading. */
  const loading = ref(false)

  /** Why the format couldn't be loaded, or null. The page shows it with Try again. */
  const error = ref<string | null>(null)

  /** What the operator has typed, in the format's shape with settings as rows; null until the format loads. */
  const draft = ref<Record<string, unknown> | null>(null)

  /** The fields the operator has been in and left, by path. Their problems are shown. */
  const visited = ref(new Set<string>())

  /** True once the operator has asked to see every problem. */
  const showAll = ref(false)

  /** The problems the backend found when the form was last saved (its 422), until their fields change. */
  const backendErrors = ref<FieldError[]>([])

  /** True while a save is in progress. */
  const saving = ref(false)

  /** Why the last save failed, when it wasn't a problem with a field (a 409 or 503, say), or null. */
  const saveError = ref<string | null>(null)

  /** The saved scenarios' IDs, and their names with each one's ID, for the "already used" checks. */
  const savedIds = ref<Set<string> | null>(null)
  const savedNames = ref<Map<string, string> | null>(null)

  /** The examples the form can start from; null until they load, and empty if they couldn't be. */
  const examples = ref<ExampleScenario[] | null>(null)

  /** Why the examples couldn't be loaded, or null. The form still works without them. */
  const examplesError = ref<string | null>(null)

  /** The form as it was when it was last emptied or filled from an example, to tell whether anything's been typed since. */
  const started = ref('')

  /** The example the form was last filled from, or null when it was last emptied. */
  const startedFrom = ref<ExampleScenario | null>(null)

  /** Whether the operator has changed the form since it was emptied or filled from an example. */
  const changed = computed(() => draft.value !== null && JSON.stringify(draft.value) !== started.value)

  /** True while Draft with AI waits for the AI planner, which can take a minute or two. */
  const drafting = ref(false)

  /** Why Draft with AI's last draft wasn't made and what to do about it, in plain words, or null. */
  const draftError = ref<string | null>(null)

  /**
   * The API's own words for that, when draftError puts it more plainly, or null. They name Ollama's
   * settings or quote the scenario validator, so the page keeps them under Technical details.
   */
  const draftErrorDetail = ref<string | null>(null)

  /**
   * The goals Draft with AI offers: each AI template's supported goals, under the template's scenario
   * name, in the examples' order. Empty until the examples load, and if they couldn't be.
   */
  const goalGroups = computed(() =>
    (examples.value ?? [])
      .filter((example) => example.source === 'ai_template' && (example.supported_goals ?? []).length > 0)
      .map((example) => ({ label: example.scenario.scenario_name, goals: [...(example.supported_goals ?? [])] })),
  )

  /** What Save would send, in the format's shape. */
  const sent = computed(() =>
    schema.value && draft.value
      ? (sentValue(schema.value, schema.value, draft.value, true) as Record<string, unknown>)
      : null,
  )

  /** Every problem the form finds, with the field it's shown under. Save stays disabled while there are any. */
  const problems = computed<FormProblem[]>(() => {
    const format = schema.value
    const scenario = sent.value
    if (!format || !scenario) return []
    const found: FieldError[] = [...checkValue(format, scenario), ...repeatedIds(scenario), ...alreadyUsed(scenario)]
    return [
      ...found.map((problem) => ({ ...problem, field: locate(format, draft.value, problem.path) })),
      // These are already at the setting's own path.
      ...settingProblems(format, draft.value).map((problem) => ({ ...problem, field: problem.path })),
    ].map(({ field, message, type }) => ({ field, message, type }))
  })

  /** The backend's problems from the last save, with the field each is shown under. */
  const backendProblems = computed<FormProblem[]>(() =>
    backendErrors.value.map(({ path, message, type }) => ({
      field: schema.value ? locate(schema.value, draft.value, path) : null,
      message,
      type,
    })),
  )

  /** The backend's problems that name no field of the form, which the page shows above Save. */
  const unplacedProblems = computed(() => backendProblems.value.filter((problem) => problem.field === null))

  /** How many fields have a problem the form found, for the line next to Save. */
  const fieldsToFix = computed(() => new Set(problems.value.map((problem) => problem.field ?? '')).size)

  /** A problem at each test case whose ID another test case has too. */
  function repeatedIds(scenario: Record<string, unknown>): FieldError[] {
    return [...repeatedTestCaseIds(scenario).values()].flat().map((index) => ({
      path: joinPath(joinPath('test_cases', index), 'test_case_id'),
      message: 'Another test case has this ID. Each test case needs its own.',
      type: 'duplicate_test_case_id',
    }))
  }

  /** A problem when a saved scenario has the ID, or another one has the name, as the backend's 409 would say. */
  function alreadyUsed(scenario: Record<string, unknown>): FieldError[] {
    const found: FieldError[] = []
    const { scenario_id: id, scenario_name: name } = scenario
    if (typeof id === 'string' && savedIds.value?.has(id)) {
      found.push({ path: 'scenario_id', message: 'A saved scenario already has this ID.', type: 'already_saved' })
    }
    const owner = typeof name === 'string' ? savedNames.value?.get(name) : undefined
    if (owner !== undefined && owner !== id) {
      found.push({ path: 'scenario_name', message: `Scenario ${owner} already has this name.`, type: 'name_in_use' })
    }
    return found
  }

  /**
   * The messages to show under a field: the form's own once the operator has been in it (or has asked
   * to see them all), and the backend's from the last save.
   */
  function messagesFor(field: string): string[] {
    const own =
      visited.value.has(field) || showAll.value ? problems.value.filter((problem) => problem.field === field) : []
    const backend = backendProblems.value.filter((problem) => problem.field === field)
    return [...new Set([...own, ...backend].map((problem) => problem.message))]
  }

  /**
   * Load the scenario format (GET /api/scenarios/schema), and start the form from it the first time,
   * or when the format has changed since. Also loads the saved scenarios for the "already used" checks,
   * and the examples to start from. Called when the New scenario page opens, and by Try again. Never
   * throws.
   */
  async function load(): Promise<void> {
    if (loading.value) return
    loading.value = true
    error.value = null
    const saved = loadSaved()
    const offered = loadExamples()
    try {
      const format = await getScenarioSchema()
      // A new format, such as 2.6.1's, may not fit what's typed, so the form starts again.
      if (draft.value === null || JSON.stringify(format) !== JSON.stringify(schema.value)) {
        schema.value = format
        startOver()
      }
    } catch (caught) {
      error.value = caught instanceof ApiError ? caught.detail : 'Something went wrong loading the scenario format.'
    } finally {
      loading.value = false
    }
    await Promise.all([saved, offered])
  }

  /** Load the examples to start from (GET /api/scenarios/examples). Without them, the form still works. */
  async function loadExamples(): Promise<void> {
    try {
      examples.value = await listExampleScenarios()
      examplesError.value = null
    } catch (caught) {
      examples.value = []
      examplesError.value = caught instanceof ApiError ? caught.detail : 'Something went wrong loading the examples.'
    }
  }

  /** Load the saved scenarios' IDs and names (GET /api/scenarios). Without them, the backend's 409 still says. */
  async function loadSaved(): Promise<void> {
    try {
      const scenarios = await listScenarios()
      savedIds.value = new Set(scenarios.map((scenario) => scenario.scenario_id))
      savedNames.value = new Map(scenarios.map((scenario) => [scenario.scenario_name, scenario.scenario_id]))
    } catch {
      savedIds.value = null
      savedNames.value = null
    }
  }

  /** Empty the form, as the format starts it: one empty test case and no settings. */
  function startOver(): void {
    restart(schema.value ? (emptyValue(schema.value, schema.value) as Record<string, unknown>) : null)
  }

  /**
   * Fill the form from an example (one of examples), to change and save as a new scenario. Its ID and
   * name are left empty for the operator's own, since a saved scenario may already have them. As with
   * startOver, nothing the form said about the last scenario is shown any more.
   */
  function startFrom(example: ExampleScenario): void {
    const format = schema.value
    if (!format) return
    const scenario: Record<string, unknown> = { ...example.scenario }
    delete scenario.scenario_id
    delete scenario.scenario_name
    restart(toFormValue(format, format, scenario) as Record<string, unknown>, example)
  }

  function restart(value: Record<string, unknown> | null, from: ExampleScenario | null = null): void {
    draft.value = value
    started.value = JSON.stringify(value)
    startedFrom.value = from
    visited.value = new Set()
    showAll.value = false
    backendErrors.value = []
    saveError.value = null
  }

  /** The operator has been in a field and left it, so its problems are shown from now on. */
  function visit(field: string): void {
    visited.value.add(field)
  }

  /** A field's value has changed, so the backend's problems with it, and the last save's message, no longer apply. */
  function edited(field: string): void {
    const format = schema.value
    backendErrors.value = backendErrors.value.filter(
      (problem) => !format || locate(format, draft.value, problem.path) !== field,
    )
    saveError.value = null
  }

  /** An item or setting was added or removed, so the backend's problems may point at the wrong field now: they go. */
  function reshaped(): void {
    backendErrors.value = []
    saveError.value = null
  }

  /**
   * Save the scenario (POST /api/scenarios), as approved. Called by the page's Save.
   *
   * Returns the saved scenario's ID, and empties the form for the next one. Returns null when it wasn't
   * saved: while the form finds problems, it shows them all instead of sending anything; when the
   * backend finds some (422), each shows under its field; otherwise saveError holds the backend's
   * message, and after a 409 the saved scenarios are loaded again, so the field that's taken says so.
   * Never throws.
   */
  async function save(): Promise<string | null> {
    const scenario = sent.value
    if (!scenario || saving.value) return null
    if (problems.value.length > 0) {
      showAll.value = true
      return null
    }
    saving.value = true
    saveError.value = null
    backendErrors.value = []
    try {
      const result = await saveScenario(scenario)
      savedIds.value?.add(result.scenario_id)
      savedNames.value?.set(result.scenario_name, result.scenario_id)
      startOver()
      return result.scenario_id
    } catch (caught) {
      if (caught instanceof ApiError && caught.status === 422 && caught.errors.length > 0) {
        backendErrors.value = caught.errors
      } else {
        saveError.value = caught instanceof ApiError ? caught.detail : 'Something went wrong saving the scenario.'
        if (caught instanceof ApiError && caught.status === 409) await loadSaved()
      }
      return null
    } finally {
      saving.value = false
    }
  }

  /**
   * Have AI draft a scenario for a goal and save it waiting for approval (POST /api/scenarios/drafts).
   * Called by the page's Draft with AI: with mode "template", the goal is one of goalGroups' and the AI
   * planner copies its template; with mode "write" (3.7), the goal is the operator's own words and the AI
   * writes the test cases and steps.
   *
   * Returns the draft's ID, for the page to open its review page. Returns null when no draft was saved,
   * with draftError saying why (and draftErrorDetail, the API's own words); after a 502, drafting again
   * often works. What's typed in the form stays as it is either way. Never throws.
   */
  async function draftWithAi(goal: string, mode: DraftMode = 'template'): Promise<string | null> {
    if (drafting.value || saving.value) return null
    drafting.value = true
    draftError.value = null
    draftErrorDetail.value = null
    try {
      const result = await draftScenario(goal, mode)
      savedIds.value?.add(result.scenario_id)
      savedNames.value?.set(result.scenario_name, result.scenario_id)
      return result.scenario_id
    } catch (caught) {
      const failure = draftFailure(caught)
      draftError.value = failure.message
      draftErrorDetail.value = failure.detail
      return null
    } finally {
      drafting.value = false
    }
  }

  /**
   * What to tell the operator when no draft was saved: what happened and what to do about it. Where the
   * API's own words would need explaining (they quote the scenario validator, or name Ollama's settings),
   * the message says it plainly and those words are the detail. Otherwise the API's words are the message.
   */
  function draftFailure(caught: unknown): { message: string; detail: string | null } {
    if (!(caught instanceof ApiError)) {
      return { message: 'No draft was saved: something went wrong drafting it.', detail: null }
    }
    const asSaid = { message: `No draft was saved. ${caught.detail}`, detail: null }
    // No answer from the backend: its status is the proxy's, and says nothing about the AI.
    if (caught.noAnswer) return asSaid
    switch (caught.status) {
      case 502:
        // Usually the model's answer wasn't a usable scenario, which a second try gets past. It's also
        // how a model that isn't installed is answered, which the System page shows.
        return {
          message:
            "No draft was saved: the AI's answer couldn't be used. Select Draft with AI again; a second " +
            'try usually works. If it keeps failing, the System page shows whether the AI is set up.',
          detail: caught.detail,
        }
      case 503:
        // Ollama can't be reached. A database that can't be reached is a 503 too, in words of its own.
        if (!/ollama/i.test(caught.detail)) return asSaid
        return {
          message:
            "No draft was saved: the AI isn't running. Start Ollama on this computer, then try again. The " +
            "System page shows whether it's running, and where to get it.",
          detail: caught.detail,
        }
      case 504:
        return { message: 'No draft was saved: the AI took too long to answer. Try again.', detail: caught.detail }
      default:
        return asSaid
    }
  }

  return {
    schema,
    loading,
    error,
    draft,
    visited,
    showAll,
    backendErrors,
    saving,
    saveError,
    savedIds,
    savedNames,
    examples,
    examplesError,
    changed,
    startedFrom,
    drafting,
    draftError,
    draftErrorDetail,
    goalGroups,
    problems,
    backendProblems,
    unplacedProblems,
    fieldsToFix,
    messagesFor,
    load,
    startOver,
    startFrom,
    visit,
    edited,
    reshaped,
    save,
    draftWithAi,
  }
})

// Content of the Help page (task 5.10.1): a simple test from the user's side, following the test
// lifecycle in the Design Document, how far the dashboard supports each step today, and the work
// left on each, with its Jira tickets.
//
// When a task finishes a step, change that step's status and details here, add its link, update
// CHECKED_ON, and update the "For now" note in views/HelpView.vue.

/** How far a step is supported. */
export type HelpStatus = 'available' | 'not-in-dashboard' | 'pending'

export const STATUS_LABELS: Record<HelpStatus, string> = {
  available: 'Available', // you can do it in the dashboard
  'not-in-dashboard': 'Not in dashboard yet', // it works, but through the API docs or a script for now
  pending: 'Pending', // not built yet
}

export interface HelpLink {
  label: string
  /** A dashboard route. */
  to: string
}

/** A piece of work a part of the diagram still needs. */
export interface WorkItem {
  /** What it adds, in a few words. */
  title: string
  /** The Jira key or keys (a range such as "SCRUM-141 to SCRUM-144"); null when no ticket covers it. */
  jira: string | null
  /** Backlog task numbers, Epic, sprint and Jira status, such as "5.5.2, Epic 5, Sprint 4, To Do". */
  detail?: string
}

/** Shown while a part of the diagram is hovered over or selected. */
export interface PartDetails {
  /** How the part fits into the dashboard. */
  dashboard: string
  /** The work left, including tickets that are In Review until they merge. */
  remaining: WorkItem[]
}

export interface LifecycleStep {
  title: string
  /** Four words or fewer: the diagram carries the meaning, so captions stay short. */
  caption: string
  /** A PrimeIcons class. */
  icon: string
  status: HelpStatus
  /** The dashboard page for an available step. */
  link?: HelpLink
  details: PartDetails
}

export interface LifecycleBar {
  text: string
  status: HelpStatus
  link?: HelpLink
  details: PartDetails
}

const RUNS: HelpLink = { label: 'Open Runs', to: '/runs' }

/** The steps, in order. */
export const STEPS: LifecycleStep[] = [
  {
    title: 'Write a scenario',
    caption: 'By you, or drafted by AI',
    icon: 'pi pi-file-edit',
    status: 'not-in-dashboard',
    details: {
      dashboard: 'The New scenario page becomes a form that shows each problem next to its field.',
      remaining: [
        { title: 'Scenario Builder form', jira: 'SCRUM-44', detail: '5.5.2, Epic 5, Sprint 4, To Do' },
        {
          title: 'Load a scenario file from the command line',
          jira: 'SCRUM-216',
          detail: '2.3.1, Epic 2, Sprint 3, In Review',
        },
        {
          title: 'Draft a scenario from a goal on the command line',
          jira: 'SCRUM-221',
          detail: '2.5.1, Epic 2, Sprint 3, To Do',
        },
        { title: 'Draft a scenario with AI from the dashboard', jira: null },
      ],
    },
  },
  {
    title: 'Approve the test plan',
    caption: 'Checked, then approved',
    icon: 'pi pi-check-circle',
    status: 'not-in-dashboard',
    details: {
      dashboard:
        'Saving a scenario checks it and creates its test plan. An AI-drafted plan then waits on a review ' +
        'page with Approve and Reject buttons, and a rejected plan never runs.',
      remaining: [
        { title: 'Approve and reject in the API', jira: 'SCRUM-43', detail: '5.5.1, Epic 5, Sprint 3, In Review' },
        { title: 'Plan approval page', jira: 'SCRUM-45', detail: '5.5.3, Epic 5, Sprint 4, To Do' },
        {
          title: 'Save AI drafts to wait for approval',
          jira: 'SCRUM-222',
          detail: '2.5.2, Epic 2, Sprint 3, To Do',
        },
        {
          title: 'Reject invalid AI drafts',
          jira: 'SCRUM-181 to SCRUM-184',
          detail: '3.3.1 to 3.3.4, Epic 3, Sprint 3, To Do',
        },
        {
          title: 'Approval workflow and gate',
          jira: 'SCRUM-185 to SCRUM-188',
          detail: '3.4.1 to 3.4.4, Epic 3, Sprint 4, To Do',
        },
      ],
    },
  },
  {
    title: 'Start a run',
    caption: 'Fresh, isolated target',
    icon: 'pi pi-play',
    status: 'pending',
    details: {
      dashboard: 'A Run button on an approved test plan starts a run and opens its page.',
      remaining: [
        { title: 'Run button and endpoint', jira: 'SCRUM-234', detail: '5.5.4, Epic 5, Sprint 4, To Do' },
        {
          title: 'Start a run from the command line',
          jira: 'SCRUM-218',
          detail: '2.3.3, Epic 2, Sprint 3, In Progress',
        },
        { title: 'Kata container isolation', jira: 'SCRUM-64', detail: '1.7, Epic 1, Sprint 4, To Do' },
        { title: 'Other kinds of environment', jira: 'SCRUM-65', detail: '1.8, Epic 1, Sprint 5, To Do' },
      ],
    },
  },
  {
    title: 'Watch the run',
    caption: 'Every action logged',
    icon: 'pi pi-eye',
    status: 'pending',
    details: {
      dashboard:
        'While a run is active, its page refreshes every 2 seconds and its event log fills as the attacker acts.',
      remaining: [
        { title: 'Run the test cases against the target', jira: null },
        {
          title: 'Log attacker events',
          jira: 'SCRUM-141 to SCRUM-144',
          detail: '4.4.1 to 4.4.4, Epic 4, Sprint 3, In Review and In Progress',
        },
        { title: "Save the run's measurements", jira: null },
        {
          title: 'Refresh an active run every 2 seconds',
          jira: 'SCRUM-52',
          detail: '5.7.1, Epic 5, not scheduled, To Do',
        },
        { title: 'Centralized telemetry', jira: 'SCRUM-150', detail: '4.6, Epic 4, Sprint 4, To Do' },
      ],
    },
  },
  {
    title: 'Review the results',
    caption: 'Pass, fail, measurements',
    icon: 'pi pi-chart-bar',
    status: 'available',
    link: RUNS,
    details: {
      dashboard:
        "Available now: the Runs list, and each run's page with its results, measurements, " +
        'cleanup check, events and kill record.',
      remaining: [
        {
          title: 'Runs list, run detail and events endpoints',
          jira: 'SCRUM-28, SCRUM-33, SCRUM-34',
          detail: '5.2.1, 5.3.1, 5.3.2, Epic 5, Sprint 3, In Review',
        },
        { title: 'Save each test case result to the run', jira: null },
        {
          title: 'Trace a failure to its environment settings',
          jira: 'SCRUM-146 to SCRUM-149',
          detail: '4.5.1 to 4.5.4, Epic 4, Sprint 3, In Progress and To Do',
        },
        {
          title: 'Sort and filter runs',
          jira: 'SCRUM-56, SCRUM-57',
          detail: '5.9.1, 5.9.2, Epic 5, not scheduled, To Do',
        },
        {
          title: 'AI summary and evaluation of results',
          jira: 'SCRUM-169, SCRUM-170',
          detail: '3.5, 3.6, Epic 3, not scheduled, To Do',
        },
      ],
    },
  },
]

/** Shown over steps 3 to 5: running the test plan again and comparing the two runs. */
export const REPEAT: LifecycleBar = {
  text: 'Run it again and compare',
  status: 'pending',
  details: {
    dashboard:
      "A Compare with… action on a run's page shows two runs side by side and highlights the test cases " +
      'whose outcome changed.',
    remaining: [
      { title: 'Compare two runs', jira: 'SCRUM-54, SCRUM-55', detail: '5.8.1, 5.8.2, Epic 5, not scheduled, To Do' },
      {
        title: 'Scenario Janitor: restore a target without rebuilding it',
        jira: 'SCRUM-63',
        detail: '1.6, Epic 1, Sprint 4, To Do',
      },
    ],
  },
}

/** Shown under steps 3 to 5: the kill switch. */
export const STOP: LifecycleBar = {
  text: 'Stop a run at any time (the results so far are kept)',
  status: 'available',
  link: RUNS,
  details: {
    dashboard: "Available now: the Kill run button on an active run's page, and the kill record on a killed run's.",
    remaining: [
      {
        title: 'Kill endpoint and kill record',
        jira: 'SCRUM-40, SCRUM-42',
        detail: '5.4.1, 5.4.3, Epic 5, Sprint 3, In Review',
      },
      {
        title: 'Stop the containers and tear down the range',
        jira: 'SCRUM-93 to SCRUM-99',
        detail: '1.5.1 to 1.5.7, Epic 1, Sprint 3, To Do',
      },
      {
        title: 'Check for leftovers after teardown',
        jira: 'SCRUM-89 to SCRUM-92',
        detail: '1.4.3 to 1.4.6, Epic 1, Sprint 3, In Review and To Do',
      },
    ],
  },
}

/** When the statuses and Jira details above were last checked. */
export const CHECKED_ON = 'November 2, 2026'

/** The backend's interactive API page, where steps 1 and 2 can be done for now. */
export const API_DOCS_URL = import.meta.env.VITE_API_DOCS_URL ?? 'http://127.0.0.1:8000/docs'

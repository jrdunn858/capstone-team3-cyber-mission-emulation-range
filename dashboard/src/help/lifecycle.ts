// Content of the Help page (task 5.10.1): a simple test from the user's side, following the test
// lifecycle in the Design Document, how far the dashboard supports each step today, the work each
// step still waits on (with its Jira tickets), and what to do meanwhile.
//
// Keeping it current:
// - Describe main as it is. Work in an open pull request is listed with its PR number.
// - When a PR merges work listed here, delete its row. A row shown under two parts is a constant
//   (EXECUTE_TEST_CASES), so delete that too. The row's "For now" line goes with it, and the part's
//   status follows by itself (statusOf). When a step gets its page in the dashboard, give it a link,
//   and say what the page does in its details.
// - Rows carry no sprints or Jira statuses, because those change more often than the code: Jira has
//   them. At the end of each sprint, open the page's link to its tickets in Jira, delete the rows
//   whose work is on main, and update CHECKED_ON.

/** How far a part of the diagram is supported. statusOf works it out. */
export type HelpStatus = 'available' | 'partly-available' | 'not-in-dashboard' | 'pending'

export const STATUS_LABELS: Record<HelpStatus, string> = {
  available: 'Available', // you can do it in the dashboard
  'partly-available': 'Partly available', // in the dashboard, with gaps the "For now" list explains
  'not-in-dashboard': 'Not in dashboard yet', // it works, but through the API docs or a command for now
  pending: 'Pending', // not built yet
}

export interface HelpLink {
  label: string
  /** A dashboard route, which may have a query. */
  to: string
}

/** A piece of work a part of the diagram still waits on. */
export interface WorkItem {
  /** What it adds, in a few words. */
  title: string
  /** Backlog task or story numbers, such as "2.6.3" or "1.6.4 to 1.6.9"; left out when no ticket covers it. */
  task?: string
  /** The Epic the work belongs to; left out with task. */
  epic?: number
  /** Its Jira keys, in order; empty when no ticket covers it. */
  jira: string[]
  /** The open pull request that adds it, while it's in review. */
  pr?: number
  /**
   * What doesn't work until it lands, and what to do meanwhile, for the page's "For now" list. Only
   * for work whose absence limits the part: a part with any such row is partly available. Text
   * between backticks shows as code.
   */
  forNow?: string
}

/** Shown while a part of the diagram is hovered over or selected. */
export interface PartDetails {
  /** How the part works in the dashboard today. */
  dashboard: string
  /** The work it still waits on. */
  remaining: WorkItem[]
}

/** What every part of the diagram has: the steps, the repeat loop and the stop bar. */
export interface LifecyclePart {
  /** The part's page in the dashboard, once it has one. */
  link?: HelpLink
  /** For a part with no page yet: whether it can be done another way, in the API docs or with a command. */
  doableElsewhere?: boolean
  details: PartDetails
}

export interface LifecycleStep extends LifecyclePart {
  title: string
  /** Four words or fewer: the diagram carries the meaning, so captions stay short. */
  caption: string
  /** A PrimeIcons class. */
  icon: string
}

export interface LifecycleBar extends LifecyclePart {
  text: string
  /** What the "For now" list calls it. */
  name: string
}

/**
 * A part's status, worked out from its page and its rows, so it changes by itself as rows are
 * deleted. A part with no page is not in the dashboard yet (when it can be done another way) or
 * pending. A part with a page is partly available while any row under it has a "For now" line, and
 * available once none does.
 */
export function statusOf(part: LifecyclePart): HelpStatus {
  if (!part.link) return part.doableElsewhere ? 'not-in-dashboard' : 'pending'
  return part.details.remaining.some((item) => item.forNow) ? 'partly-available' : 'available'
}

const RUNS: HelpLink = { label: 'Open Runs', to: '/runs' }
const WAITING_SCENARIOS: HelpLink = { label: 'Open Scenarios', to: '/scenarios?approval_status=pending_approval' }
const APPROVED_SCENARIOS: HelpLink = { label: 'Open Scenarios', to: '/scenarios?approval_status=approved' }

/** Under Watch and Review: until test cases run, a run has no results or events. */
const EXECUTE_TEST_CASES: WorkItem = {
  title: 'Run each test case and record its result and events',
  task: '2.6.3',
  epic: 2,
  jira: ['SCRUM-246'],
  forNow:
    "Nothing runs a scenario's test cases yet, so every run ends as failed, with each test case Not run. " +
    'The run still creates its target, starts it, removes it and checks the cleanup.',
}

/** The steps, in order. */
export const STEPS: LifecycleStep[] = [
  {
    title: 'Write a scenario',
    caption: 'By you, or drafted by AI',
    icon: 'pi pi-file-edit',
    link: { label: 'Open New scenario', to: '/scenarios/new' },
    details: {
      dashboard:
        'The New scenario page: choose the target template from a list, or start from one of the examples ' +
        'and change it, then save it. A scenario you write is approved, so it can be run straight away. ' +
        'Every saved scenario is on the Scenarios page.',
      remaining: [
        { title: 'Steps and a pass check in the scenario format', task: '2.6.1', epic: 2, jira: ['SCRUM-251'] },
        {
          title: 'Draft a scenario with AI on the New scenario page',
          task: '5.5.2',
          epic: 5,
          // The dashboard's box waits on 3.4.2's endpoint, which saves a draft for review.
          jira: ['SCRUM-44', 'SCRUM-186'],
          forNow:
            'Draft one from the command line with `generate_scenario.py "your goal" --save`. It then waits on ' +
            'the Scenarios page for review. Goals worded like the AI\'s examples, such as "Verify that the target ' +
            'runs Ubuntu 24.04", work best; other wording often gets an error.',
        },
        {
          title: 'Change or delete a saved scenario from the dashboard',
          jira: [],
          forNow: 'Change one with `load_scenario.py --save`, or delete one in the API docs (not once it has runs).',
        },
      ],
    },
  },
  {
    title: 'Approve the test plan',
    caption: 'Checked, then approved',
    icon: 'pi pi-check-circle',
    link: WAITING_SCENARIOS,
    details: {
      dashboard:
        'Saving a scenario checks it and creates its test plan. One you write is approved straight away, and ' +
        'an AI draft waits. Open it from the Scenarios page and select Review to approve it, or reject it with ' +
        'a reason. A rejected plan never runs.',
      remaining: [
        {
          title: 'Approval workflow and audit',
          task: '3.4.1 to 3.4.4',
          epic: 3,
          jira: ['SCRUM-185', 'SCRUM-186', 'SCRUM-187', 'SCRUM-188'],
        },
      ],
    },
  },
  {
    title: 'Start a run',
    caption: 'Fresh, isolated target',
    icon: 'pi pi-play',
    link: APPROVED_SCENARIOS,
    details: {
      dashboard:
        "Run on an approved scenario's page starts a run on a new, isolated target and opens the run's page. " +
        "The target is removed when the run ends. A run that can't start ends as error, and its page says why.",
      remaining: [
        {
          title: "Targets with something to test, and the scenario's other settings applied",
          jira: [],
          forNow:
            'The target is Ubuntu 24.04 with a shell and ping, and nothing listening (no SSH server). Only two ' +
            'settings change it: profile (baseline or lab) and replicas (how many targets). The others are ' +
            'recorded on the run but not applied.',
        },
        { title: 'Kata container isolation', task: '1.7', epic: 1, jira: ['SCRUM-64'] },
        { title: 'Other kinds of environment', task: '1.8', epic: 1, jira: ['SCRUM-65'] },
      ],
    },
  },
  {
    title: 'Watch the run',
    caption: 'Every action logged',
    icon: 'pi pi-eye',
    link: RUNS,
    details: {
      dashboard:
        "An active run's page shows its status, timing and settings, with Kill run. Select Refresh to see it " +
        "change. Once test cases run, the page also shows each result and the attacker's actions as they're " +
        'recorded.',
      remaining: [
        EXECUTE_TEST_CASES,
        {
          title: 'Refresh an active run every 2 seconds',
          task: '5.7.1',
          epic: 5,
          jira: ['SCRUM-52'],
          forNow: "Pages don't update by themselves: select Refresh on the run's page.",
        },
        {
          title: 'Recover a run cut short when the backend stops',
          task: '5.14.4',
          epic: 5,
          jira: ['SCRUM-249'],
          forNow: 'If the backend stops during a run, the run stays active: Kill run ends it and cleans up.',
        },
        {
          // 4.6 and 4.7 are built (PR 72): each run records what its targets were seen doing
          // (GET /api/runs/{run_id}/environment-events), and saved runs can be copied to OpenSearch and
          // searched from the command line. No ticket covers showing them in the dashboard yet.
          title: "Show a run's environment events in the dashboard",
          jira: [],
        },
      ],
    },
  },
  {
    title: 'Review the results',
    caption: 'Pass, fail, measurements',
    icon: 'pi pi-chart-bar',
    link: RUNS,
    details: {
      dashboard:
        "The Runs list, and each run's page: its test case results, measurements, cleanup check and events, " +
        'why it ended as error, and the kill record.',
      remaining: [
        EXECUTE_TEST_CASES,
        {
          title: "Record the run's peak CPU and memory",
          task: '5.14.2',
          epic: 5,
          jira: ['SCRUM-247'],
          pr: 67,
          forNow: "A real run's peak CPU and memory show Not recorded. The sample runs show what they'll look like.",
        },
        {
          // 4.8 is built (PR 72): each run saves an attack footprint when it ends
          // (GET /api/runs/{run_id}/attack-footprint/stored). No ticket covers showing it yet.
          title: "Show a run's attack footprint on its page",
          jira: [],
        },
        { title: 'Sort and filter runs', task: '5.9.1, 5.9.2', epic: 5, jira: ['SCRUM-56', 'SCRUM-57'] },
        { title: 'AI summary and evaluation of results', task: '3.5, 3.6', epic: 3, jira: ['SCRUM-169', 'SCRUM-170'] },
      ],
    },
  },
]

/** Shown over steps 3 to 5: running the test plan again and comparing the two runs. */
export const REPEAT: LifecycleBar = {
  text: 'Run it again and compare',
  name: 'Run it again and compare',
  link: APPROVED_SCENARIOS,
  details: {
    dashboard: "Select Run on the scenario's page again. Each run gets its own ID, page and new target.",
    remaining: [
      {
        title: 'Compare two runs',
        task: '5.8.1, 5.8.2',
        epic: 5,
        jira: ['SCRUM-54', 'SCRUM-55'],
        forNow: "To compare two runs, open each one's page.",
      },
      {
        // 1.6.4 to 1.6.9 are built: the Janitor cleans a range made by hand from the command line. No
        // ticket covers what calls it for runs yet (SCRUM-63's notes).
        title: 'Scenario Janitor: let runs reuse a target it cleaned in place',
        jira: [],
      },
    ],
  },
}

/** Shown under steps 3 to 5: the kill switch. */
export const STOP: LifecycleBar = {
  text: 'Stop a run at any time (the results so far are kept)',
  name: 'Stop a run',
  link: RUNS,
  details: {
    dashboard:
      "Kill run on an active run's page stops it at once. Its target is removed straight away, anything left " +
      'goes through the normal cleanup, and the page then shows who stopped it, when and why. The System page ' +
      'shows any environment left behind.',
    remaining: [
      { title: 'Stop the run pipeline when the run is killed', task: '5.14.3', epic: 5, jira: ['SCRUM-248'], pr: 67 },
    ],
  },
}

/** Every part of the diagram with its name, in the order the page reads: the steps, then the two bars. */
const PARTS: { name: string; part: LifecyclePart }[] = [
  ...STEPS.map((step) => ({ name: step.title, part: step })),
  { name: REPEAT.name, part: REPEAT },
  { name: STOP.name, part: STOP },
]

/** One part's lines in the "For now" list. */
export interface ForNowGroup {
  /** The part's name. */
  part: string
  /** Its rows that have a "For now" line. */
  items: WorkItem[]
}

/** The "For now" list: every row with a line, once (under the first part it appears in), in diagram order. */
export const FOR_NOW: ForNowGroup[] = (() => {
  const seen = new Set<WorkItem>()
  const groups: ForNowGroup[] = []
  for (const { name, part } of PARTS) {
    const items = part.details.remaining.filter((item) => item.forNow && !seen.has(item))
    items.forEach((item) => seen.add(item))
    if (items.length > 0) groups.push({ part: name, items })
  }
  return groups
})()

/** Every Jira key on the page, once each, in the order they appear. */
export const JIRA_KEYS: string[] = [
  ...new Set(PARTS.flatMap(({ part }) => part.details.remaining.flatMap((item) => item.jira))),
]

/** When the rows above were last checked against main and Jira. */
export const CHECKED_ON = 'November 15, 2026'

/** The backend's interactive API page, where some things can be done for now. */
export const API_DOCS_URL = import.meta.env.VITE_API_DOCS_URL ?? 'http://127.0.0.1:8000/docs'

/** The team's Jira site. */
export const JIRA_URL = 'https://full-visibility-ocmer.atlassian.net'

/** The team's repository on GitHub. */
export const REPO_URL = 'https://github.com/jrdunn858/capstone-team3-cyber-mission-emulation-range'

/** A Jira search that lists these tickets. */
export function jiraSearchUrl(keys: string[]): string {
  return `${JIRA_URL}/issues?jql=${encodeURIComponent(`key in (${keys.join(', ')}) ORDER BY key`)}`
}

/** One ticket's page, or a search that lists several. */
export function jiraUrl(keys: string[]): string {
  return keys.length === 1 ? `${JIRA_URL}/browse/${keys[0]}` : jiraSearchUrl(keys)
}

/** The keys as one label: "SCRUM-104 to SCRUM-109" for three or more in a row, otherwise listed. */
export function jiraLabel(keys: string[]): string {
  const numbers = keys.map((key) => Number(key.slice(key.lastIndexOf('-') + 1)))
  const inARow = numbers.every((number, index) => number === (numbers[0] ?? 0) + index)
  return keys.length >= 3 && inARow ? `${keys[0]} to ${keys[keys.length - 1]}` : keys.join(', ')
}

export function pullRequestUrl(pr: number): string {
  return `${REPO_URL}/pull/${pr}`
}

/** Where a "For now" line goes away, in a few words: "2.6.3", "5.14.2, in review in PR 67" or "no ticket yet". */
export function workSource(item: WorkItem): string {
  const parts = [item.task ?? 'no ticket yet']
  if (item.pr) parts.push(`in review in PR ${item.pr}`)
  return parts.join(', ')
}

/** Text split at its backticks, so the parts between them can show as code. */
export function codeSegments(text: string): { text: string; code: boolean }[] {
  return text
    .split('`')
    .map((segment, index) => ({ text: segment, code: index % 2 === 1 }))
    .filter((segment) => segment.text !== '')
}

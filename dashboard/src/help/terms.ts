// Terms explained on the Help page (task 5.10.1), grouped in the order a test uses them, with a
// small diagram of how a scenario, a test plan, a run and a range relate. Each term uses the words the
// rest of the dashboard uses. The examples come from the repository's example scenarios
// (data/examples/valid/multi-step-audit.json and tool-network-check.json), the AI's approved templates
// (data/ai/approved-templates.json), the demo runs (backend/scripts/seed_demo_runs.py), the lab
// profile's configuration (config/lab/target.conf) and the Janitor's baseline manifest
// (config/default/baseline/manifest.json).

export interface Term {
  term: string
  /** A few short sentences. */
  definition: string
  /** A concrete case from OCMER itself. */
  example: string
}

export interface TermGroup {
  title: string
  terms: Term[]
}

/** One box in the diagram of how the main terms relate. */
export interface RelationBox {
  term: string
  /** Four words or fewer. */
  caption: string
  /** A PrimeIcons class. */
  icon: string
}

/** Scenario, Test plan, Run and Range in order, with Target template pointing back at Range. */
export const RELATION_BOXES: RelationBox[] = [
  { term: 'Scenario', caption: 'The test you write', icon: 'pi pi-file-edit' },
  { term: 'Test plan', caption: 'Checked, then approved', icon: 'pi pi-check-circle' },
  { term: 'Run', caption: 'One time it runs', icon: 'pi pi-play' },
  { term: 'Range', caption: 'Where that run happens', icon: 'pi pi-server' },
  { term: 'Target template', caption: 'Recipe for the target', icon: 'pi pi-clone' },
]

/** The labels on the arrows between the boxes, in order. The last arrow points back at Range. */
export const RELATION_LINKS = ['saved as', 'run as often as you like', 'each gets its own', 'built from']

export const RELATION_SUMMARY =
  'Saving a scenario creates its test plan, and an approved plan can run many times. ' +
  "Each run gets its own range, built from the scenario's target template."

export const TERM_GROUPS: TermGroup[] = [
  {
    title: 'Planning a test',
    terms: [
      {
        term: 'Scenario',
        definition:
          'The test you write: what it runs against (its target template), the vulnerability or capability ' +
          'under test, its environment settings and its test cases. Each scenario needs its own ID and its own ' +
          "name. The ID is a permanent code without spaces, used in the scenario's web address and by its runs. " +
          'The name is the title people see in lists and at the top of its page.',
        example:
          '"Multi-step Linux target configuration audit" (scn-multi-step-audit): on linux-basic with the lab ' +
          'profile, four test cases check the operating system, the /target-data folder and its permissions, ' +
          'and the lab configuration.',
      },
      {
        term: 'Test case',
        definition:
          'One thing to check: what it does (the action), what a pass looks like in words (the expected ' +
          "outcome), and its steps, the commands that decide whether it passed. A scenario's test cases run in " +
          'order.',
        example:
          'tc-profile: "Read the profile from the target\'s configuration file" (the action), expecting "The ' +
          'target has the lab configuration" (the expected outcome).',
      },
      {
        term: 'Step',
        definition:
          'A command a test case runs, and how to tell it passed: the exit code it should end with, and text ' +
          'its output must contain if you want. It runs in a target, or in the tool container if you choose. ' +
          'Each step has a time limit, 30 seconds unless it says otherwise. Steps run in order, and the first ' +
          "one that doesn't pass ends its test case.",
        example:
          'tc-profile\'s step, cat /etc/ocmer/config/target.conf, passes if it exits with 0 and its output ' +
          'contains "profile=lab", within 10 seconds.',
      },
      {
        term: 'Test plan',
        definition:
          'What a scenario becomes once OCMER has checked it for mistakes and saved it: the scenario with its ' +
          'approval. Only an approved plan can run. One you write is approved straight away, and an AI draft ' +
          'waits for a person to review it. When you change a saved plan it stays approved; a change from the ' +
          "AI waits for approval again. A rejected plan can't be changed.",
        example:
          'Saving scn-multi-step-audit creates its plan, approved and ready to run. The AI draft ' +
          'scn-linux-basic-os-check waits for approval; if it\'s rejected ("Out of scope"), it never runs.',
      },
      {
        term: 'Draft with AI (the AI planner)',
        definition:
          "OCMER's AI, on the New scenario page. It runs on this computer (it needs Ollama) and drafts a " +
          'scenario from a goal in one of two ways. From a template, it picks one of its approved templates: ' +
          'an operating system check or a data folder check. Written by the AI, it writes the test cases and ' +
          'their commands itself for the linux-basic target, using only what its policy says that target and ' +
          "the approved tool images have. Either way the draft waits for a person's approval. It refuses a " +
          "goal it can't check, and the backend logs each refusal.",
        example:
          'The goal "Verify that the target runs Ubuntu 24.04" becomes the draft scn-linux-basic-os-check, ' +
          'whose step reads /etc/os-release. Written by the AI, "Check that SSH password authentication is ' +
          'disabled" is refused: linux-basic has no SSH server. Write that scenario on linux-ssh yourself.',
      },
      {
        term: 'Try it (a trial)',
        definition:
          "On a draft's review page: runs the draft's test cases once on a temporary range of its own, then " +
          "removes the range. You see each test case's result before you decide. Nothing is saved, and it " +
          "doesn't approve the draft. One draft is tried at a time.",
        example:
          'Trying scn-lab-hostname-check shows its one test case passed, and that its range trial-20261201-… ' +
          'was removed.',
      },
    ],
  },
  {
    title: 'Running a test',
    terms: [
      {
        term: 'Run',
        definition:
          'One time a test plan runs, in its own range, with its own run ID. It goes from pending to ' +
          'running, then ends as passed, failed, killed or error. A run that ends as error says why on its page.',
        example:
          'run-20261105-140211-482913 is one run of scn-multi-step-audit. Running it again creates a new run ' +
          'with a new ID.',
      },
      {
        term: 'Range',
        definition:
          'Everything one run gets: its targets, its tool container if the scenario names a tool image, and ' +
          "the private network between them. It's built for the run and removed when the run ends, and nothing " +
          'is shared between runs. The System page lists every range and points out any left behind.',
        example:
          "run-demo-0005's range: the target ocmer-run-demo-0005-linux-target-1 on the private network " +
          'ocmer-run-demo-0005-network.',
      },
      {
        term: 'Target',
        definition:
          "One machine a run tests: a container built from the scenario's target template, with its profile's " +
          'configuration. A run has one target, or more with replicas, and target steps run in the first.',
        example: 'ocmer-run-demo-0005-linux-target-1, an Ubuntu 24.04 container with everyday Linux commands and ping.',
      },
      {
        term: 'Target template',
        definition:
          'A reusable recipe for a target: what kind of machine it is, and what each profile changes on it. ' +
          "Every run's range is built from one: the scenario's own, or the one Run with… gives the run.",
        example:
          'linux-basic (an Ubuntu 24.04 container), and linux-ssh (the same with an SSH server on port 22, ' +
          'where the baseline profile turns password login off and lab turns it on).',
      },
      {
        term: 'Environment settings',
        definition:
          "A scenario's settings for its run. Three change what's built: profile (which configuration the " +
          'targets get: baseline, the default, or lab; default means the same as baseline; what each changes ' +
          'depends on the target template), replicas (how many targets, 1 to 5; the New scenario form and Run ' +
          'with… call it Targets) and tool image. You can add other settings as names and values; they are kept ' +
          "as notes: saved with the run, but they don't change anything yet. The run page shows the values a " +
          'run used.',
        example:
          'On linux-basic, profile=lab gives each target the lab configuration file, ' +
          '/etc/ocmer/config/target.conf, with profile=lab and hostname=ocmer-lab-target. On linux-ssh it also ' +
          'turns SSH password login on.',
      },
      {
        term: 'Tool container',
        definition:
          'The tool under test, from any Docker image a scenario names as its tool image. A run starts it next ' +
          'to its targets, on their private network with no internet, and removes it with them. Steps set to ' +
          'run in the tool run there. Docker downloads the image the first time, which can take a while.',
        example:
          "scn-tool-network-check's alpine:3.20 container pings the targets, and finds it can't reach the " +
          'internet, the backend or the database.',
      },
      {
        term: 'Event log',
        definition:
          'What a run did, in order: each step\'s command, as it started, with its test case. Each line is an ' +
          'attacker event. The sample runs also show other kinds of action, such as reading a file.',
        example:
          '14:02:17, tc-profile, Ran a command: "In target ocmer-run-…-linux-target-1: cat ' +
          '/etc/ocmer/config/target.conf"',
      },
      {
        term: 'Scenario Janitor',
        definition:
          'Restores a target to its clean starting state in place, without rebuilding it. For now it works from ' +
          'the command line on ranges made by hand: verify_baseline.py compares a target with that clean state, ' +
          "and cleanup_range.py restores it. Runs don't use it yet, since each run gets new targets.",
        example:
          "A file left in /target-data or /tmp isn't part of the clean state, so the baseline check reports the " +
          'target as not clean, and the cleanup deletes the file.',
      },
      {
        term: 'Kill switch',
        definition:
          "Kill run, on a run's page, stops a pending or running run at once. Its range is removed straight " +
          'away, and anything left goes through the normal cleanup. The results so far are kept, with who ' +
          'stopped the run, when and why.',
        example:
          'Killed by operator because "Target CPU pinned at 100%": the range is removed, tc-01\'s pass is ' +
          'kept and tc-02 becomes not run.',
      },
    ],
  },
  {
    title: 'Reviewing results',
    terms: [
      {
        term: 'Test case result',
        definition:
          "Pass when every step passed, fail when one didn't, error when a step ran out of time, printed too " +
          'much or couldn\'t run, and not run when the test case has no steps or the run was killed first. ' +
          'Each comes with what was observed, step by step.',
        example:
          'On the baseline profile, tc-profile fails: its output says profile=baseline, not profile=lab. On ' +
          'the lab profile it passes.',
      },
      {
        term: 'Measurements',
        definition: "The run's duration, peak CPU (percent of one core, so it can go over 100) and peak memory.",
        example: '3 min 36 s, peak CPU 150% (one and a half cores) and peak memory 412 MB.',
      },
      {
        term: 'Cleanup check',
        definition: 'After teardown, OCMER checks that nothing was left behind (verified) or lists what was (failed).',
        example: 'Failed: "Still present after teardown: container ocmer-run-demo-0005-linux-target-1."',
      },
      {
        term: 'Comparison of runs',
        definition:
          "Runs of one scenario side by side, each headed by its target template and the settings it ran with, " +
          "and the ones that differ are marked. Each test case's row has " +
          "every run's result, and is highlighted when they differ; open it to see each step's command and how " +
          "it ended in each run. Run with… on a scenario's page runs it with several settings, such as on " +
          'linux-basic and on linux-ssh, or on the baseline and lab profiles, and opens their comparison, and ' +
          "Compare with… on a run's page adds other runs of its scenario.",
        example:
          'scn-audit on the baseline and lab profiles: tc-profile is highlighted, and its step cat ' +
          '/etc/ocmer/config/target.conf printed profile=baseline in one run and profile=lab in the other.',
      },
    ],
  },
]

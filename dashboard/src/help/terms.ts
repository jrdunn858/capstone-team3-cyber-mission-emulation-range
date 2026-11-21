// Terms explained on the Help page (task 5.10.1), grouped in the order a test uses them, with a
// small diagram of how a scenario, a test plan, a run and a range relate. The examples come from the
// repository's example scenario (data/scenario.example.json), the AI's approved templates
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
          'The test you write: the target template, the vulnerability or capability under test, the ' +
          'environment settings and the test cases. Saving it creates a test plan. Each scenario needs its ' +
          'own ID and its own name. The ID is a permanent code for the system, used in the scenario\'s web ' +
          'address, by its runs and by commands, and it can\'t have spaces. The name is the title people ' +
          'see in lists and at the top of its page.',
        example:
          '"SSH password authentication configuration check" (scn-ssh-password-auth-check): on linux-basic ' +
          'with ssh_password_auth set to yes, it reads that setting (tc-01) and connects on port 22 (tc-02).',
      },
      {
        term: 'Test case',
        definition:
          'One thing to try against the target (the action) and the result that counts as a pass (the ' +
          "expected outcome). A scenario's test cases run in order.",
        example:
          'tc-01: "Read the SSH password-authentication setting from the target configuration" (the action), ' +
          'which passes if "The setting is enabled" (the expected outcome).',
      },
      {
        term: 'Test plan',
        definition:
          'A scenario once OCMER has checked it for errors and saved it, with its approval status. Only an ' +
          'approved plan can run: one you save is approved straight away, and an AI draft waits for a person. ' +
          'Changing a saved plan clears that decision, so an AI draft needs approving again, and a rejected ' +
          "plan can't be changed.",
        example:
          'Saving scn-ssh-password-auth-check creates its plan, approved and ready to run. The AI draft ' +
          'scn-linux-basic-os-check is saved as a plan waiting for approval; if it\'s rejected ("Out of ' +
          'scope"), it never runs.',
      },
      {
        term: 'AI Test Architect',
        definition:
          "OCMER's AI, which runs locally and drafts a scenario from a short goal by picking one of its approved " +
          'templates (an operating system check or a data folder check). It refuses a goal no template covers, ' +
          'and the backend logs each refusal.',
        example:
          'The goal "Verify that the target runs Ubuntu 24.04" becomes the draft scenario ' +
          'scn-linux-basic-os-check, whose test case reads /etc/os-release.',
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
          'run-20261105-140211-482913 is one run of scn-ssh-password-auth-check. Running it again creates ' +
          'a new run with a new ID.',
      },
      {
        term: 'Range',
        definition:
          'The isolated targets and private network built for one run, and torn down when it ends. Nothing ' +
          'is shared between runs. The System page lists every range and points out any left behind. ' +
          'Starting a range from the command line (start_range.py) also checks that its targets can reach ' +
          'each other.',
        example:
          "run-demo-0005's range: the containers ocmer-run-demo-0005-linux-target-1 (and so on) on the " +
          'private network ocmer-run-demo-0005-network.',
      },
      {
        term: 'Target template',
        definition: 'A reusable recipe for a target machine. Every range is built from one.',
        example: 'linux-basic (an Ubuntu 24.04 container), the only template so far.',
      },
      {
        term: 'Profile',
        definition:
          'Which configuration a target starts with: baseline (the default) or lab. A scenario sets it in its ' +
          'environment settings, next to replicas (how many targets), and the run page shows the values used.',
        example:
          'profile=lab gives each target the lab configuration file, /etc/ocmer/config/target.conf, with ' +
          'profile=lab and hostname=ocmer-lab-target.',
      },
      {
        term: 'Attacker event',
        definition:
          'One timed action the attacker took during a run, such as connecting to the target or reading a ' +
          "file. The run's event log lists them in order.",
        example: '14:02:17, test case tc-01, file_read: "Read /etc/ssh/sshd_config."',
      },
      {
        term: 'Scenario Janitor',
        definition:
          'Restores a target to its clean starting state in place, without rebuilding it. For now it works from ' +
          'the command line on ranges made by hand: verify_baseline.py compares a target with that clean state, ' +
          "and cleanup_range.py restores it. Runs don't use it yet, since each run gets a new target.",
        example:
          "A file left in /target-data or /tmp isn't part of the clean state, so the baseline check reports the " +
          'target as not clean, and the cleanup deletes the file.',
      },
      {
        term: 'Kill switch',
        definition:
          'Stops a pending or running run at once. Its range is removed straight away, and anything left goes ' +
          'through the normal cleanup. The results so far are kept, with who stopped the run, when and why.',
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
          'Pass, fail, not run (it never ran, for example because the run was killed first) or error, with what ' +
          'was actually observed.',
        example: 'tc-01 passed (observed "The setting is enabled"); tc-02 was not run, because the run was killed.',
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
    ],
  },
]

// A run's settings as Run with… chooses them (5.8.3, 5.8.4) and the comparison of runs shows them
// (5.8.1): the target template its targets are built from (1.8.1), the profile they get and how many
// targets it starts. They're the settings a run can be given in place of its scenario's own; the tool
// image is always the scenario's.

import type { Profile, ScenarioSchema } from '@/api/types'
import { resolve } from '@/utils/scenarioFormat'

/** The profiles to choose from. default is another name for baseline, so it isn't offered. */
export const PROFILE_CHOICES: readonly Profile[] = ['baseline', 'lab']

/** How many targets a run can start. */
export const REPLICAS_MIN = 1
export const REPLICAS_MAX = 5

/** The most settings one Run with… can run a scenario with: the API's MAX_RUNS_TO_COMPARE. */
export const MAX_SETTINGS = 4

/** One settings as Run with… holds it: always all three, so what's run is what's shown. */
export interface ChosenSettings {
  /** The target template the run's targets are built from, e.g. linux-ssh (1.8.1). */
  target_template: string
  profile: Profile
  replicas: number
}

/** A profile under the name Run with… offers it: default is baseline, an unknown one stays as it is. */
export function profileChoice(profile: string | undefined): Profile {
  if (profile === undefined || profile === 'default') return 'baseline'
  return profile as Profile
}

/**
 * The settings a scenario (or a run) has: its target template, and its environment_config's profile
 * and replicas, or baseline and 1 when it has none, as a run starts with them.
 */
export function settingsOf(source: {
  target_template: string
  environment_config: Record<string, string>
}): ChosenSettings {
  const replicas = Number(source.environment_config.replicas ?? REPLICAS_MIN)
  return {
    target_template: source.target_template,
    profile: profileChoice(source.environment_config.profile),
    replicas: Number.isInteger(replicas) ? replicas : REPLICAS_MIN,
  }
}

/**
 * The target templates a run can be given (1.8.1): the ones the scenario format lists under
 * target_template (GET /api/scenarios/schema), as the New scenario form offers them. Empty when the
 * format lists none.
 */
export function targetTemplatesOf(format: ScenarioSchema): string[] {
  const field = resolve(format, format.properties?.target_template)
  return Array.isArray(field?.enum) ? field.enum.filter((choice): choice is string => typeof choice === 'string') : []
}

/**
 * What a run runs on, for example "linux-ssh, lab profile, 2 targets". The template comes first, since
 * runs of one scenario can be of different target types (1.8) and that changes the most.
 */
export function describeSettings(settings: ChosenSettings): string {
  const targets = settings.replicas === 1 ? 'target' : 'targets'
  return `${settings.target_template}, ${settings.profile} profile, ${settings.replicas} ${targets}`
}

/** What a run ran on: its target template and settings, as describeSettings says them. */
export function describeRun(run: { target_template: string; environment_config: Record<string, string> }): string {
  return describeSettings(settingsOf(run))
}

/** Two settings with the same key give the same environment: one target template, profile and number of targets. */
export function settingsKey(settings: ChosenSettings): string {
  return `${settings.target_template}:${profileChoice(settings.profile)}:${settings.replicas}`
}

/**
 * The settings to add after these, for comparing: the same target template and number of targets on
 * the next profile that isn't taken yet, or else the same profile and number of targets on the next
 * target template, or else the first free number of targets, on the same template first. templates are
 * the ones to choose from (targetTemplatesOf); a template the settings already have is kept too. Null
 * when every choice is taken.
 */
export function nextSettings(taken: ChosenSettings[], templates: readonly string[] = []): ChosenSettings | null {
  const used = new Set(taken.map(settingsKey))
  const last = taken.at(-1)
  const lastTemplate = last?.target_template ?? templates[0]
  if (lastTemplate === undefined) return null
  const profile = last?.profile ?? PROFILE_CHOICES[0]!
  const replicas = last?.replicas ?? REPLICAS_MIN
  const allTemplates = [...new Set([lastTemplate, ...templates, ...taken.map((entry) => entry.target_template)])]
  const candidates: ChosenSettings[] = [
    ...PROFILE_CHOICES.map((choice) => ({ target_template: lastTemplate, profile: choice, replicas })),
    ...allTemplates.map((template) => ({ target_template: template, profile, replicas })),
    ...allTemplates.flatMap((template) =>
      PROFILE_CHOICES.flatMap((choice) =>
        Array.from({ length: REPLICAS_MAX - REPLICAS_MIN + 1 }, (_, index) => ({
          target_template: template,
          profile: choice,
          replicas: REPLICAS_MIN + index,
        })),
      ),
    ),
  ]
  return candidates.find((candidate) => !used.has(settingsKey(candidate))) ?? null
}

/** The numbers (from 1) of the first two settings that give the same environment, or null if none do. */
export function repeatedSettings(settings: ChosenSettings[]): [number, number] | null {
  const seen = new Map<string, number>()
  for (const [index, entry] of settings.entries()) {
    const key = settingsKey(entry)
    const first = seen.get(key)
    if (first !== undefined) return [first + 1, index + 1]
    seen.set(key, index)
  }
  return null
}

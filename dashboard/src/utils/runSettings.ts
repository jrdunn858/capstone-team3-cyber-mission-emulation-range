// A run's settings as Run with… chooses them (5.8.3, 5.8.4) and the comparison of runs shows them
// (5.8.1): the profile its targets get and how many targets it starts. They're the two settings a run
// can be given in place of its scenario's own; the tool image is always the scenario's.

import type { Profile } from '@/api/types'

/** The profiles to choose from. default is another name for baseline, so it isn't offered. */
export const PROFILE_CHOICES: readonly Profile[] = ['baseline', 'lab']

/** How many targets a run can start. */
export const REPLICAS_MIN = 1
export const REPLICAS_MAX = 5

/** The most settings one Run with… can run a scenario with: the API's MAX_RUNS_TO_COMPARE. */
export const MAX_SETTINGS = 4

/** One settings as Run with… holds it: always both, so what's run is what's shown. */
export interface ChosenSettings {
  profile: Profile
  replicas: number
}

/** A profile under the name Run with… offers it: default is baseline, an unknown one stays as it is. */
export function profileChoice(profile: string | undefined): Profile {
  if (profile === undefined || profile === 'default') return 'baseline'
  return profile as Profile
}

/**
 * The settings a scenario (or a run) has, from its environment_config: its profile and replicas, or
 * baseline and 1 when it has none, as a run starts with them.
 */
export function settingsOf(environmentConfig: Record<string, string>): ChosenSettings {
  const replicas = Number(environmentConfig.replicas ?? REPLICAS_MIN)
  return {
    profile: profileChoice(environmentConfig.profile),
    replicas: Number.isInteger(replicas) ? replicas : REPLICAS_MIN,
  }
}

/** For example "lab profile, 2 targets". */
export function describeSettings(settings: ChosenSettings): string {
  return `${settings.profile} profile, ${settings.replicas} ${settings.replicas === 1 ? 'target' : 'targets'}`
}

/**
 * What a run ran on: its target template and settings, for example "linux-ssh, lab profile, 2 targets".
 * The template comes first, since runs of one scenario can be of different target types (1.8) and
 * that changes the most.
 */
export function describeRun(run: { target_template: string; environment_config: Record<string, string> }): string {
  return `${run.target_template}, ${describeSettings(settingsOf(run.environment_config))}`
}

/** Two settings with the same key give the same environment. */
export function settingsKey(settings: ChosenSettings): string {
  return `${profileChoice(settings.profile)}:${settings.replicas}`
}

/**
 * The settings to add after these, for comparing: the same number of targets on the next profile that
 * isn't taken yet, or else the first free number of targets on the first profile. Null when every
 * choice is taken.
 */
export function nextSettings(taken: ChosenSettings[]): ChosenSettings | null {
  const used = new Set(taken.map(settingsKey))
  const last = taken.at(-1) ?? { profile: PROFILE_CHOICES[0]!, replicas: REPLICAS_MIN }
  const candidates: ChosenSettings[] = [
    ...PROFILE_CHOICES.map((profile) => ({ profile, replicas: last.replicas })),
    ...PROFILE_CHOICES.flatMap((profile) =>
      Array.from({ length: REPLICAS_MAX - REPLICAS_MIN + 1 }, (_, index) => ({ profile, replicas: REPLICAS_MIN + index })),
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

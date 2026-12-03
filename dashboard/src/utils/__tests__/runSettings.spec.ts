// Unit tests for the run settings Run with… chooses and the comparison of runs shows (5.8.3, 5.8.4,
// 5.8.1), with the target template a run can be given (1.8.1).
import { describe, expect, it } from 'vitest'

import type { ScenarioSchema } from '@/api/types'
import {
  describeRun,
  describeSettings,
  nextSettings,
  repeatedSettings,
  settingsKey,
  settingsOf,
  targetTemplatesOf,
  type ChosenSettings,
} from '@/utils/runSettings'

const BASIC = 'linux-basic'
const SSH = 'linux-ssh'
const TEMPLATES = [BASIC, SSH]

/** Settings on linux-basic unless they say otherwise. */
const on = (settings: Partial<ChosenSettings>): ChosenSettings => ({
  target_template: BASIC,
  profile: 'baseline',
  replicas: 1,
  ...settings,
})

describe('settingsOf', () => {
  it("reads a scenario's or a run's target template, profile and replicas, with baseline and 1 for what it leaves out", () => {
    expect(settingsOf({ target_template: BASIC, environment_config: {} })).toEqual({
      target_template: BASIC,
      profile: 'baseline',
      replicas: 1,
    })
    expect(
      settingsOf({ target_template: SSH, environment_config: { profile: 'lab', replicas: '3', tool_image: 'alpine:3.20' } }),
    ).toEqual({ target_template: SSH, profile: 'lab', replicas: 3 })
  })

  it('takes default as baseline, its other name', () => {
    expect(settingsOf({ target_template: BASIC, environment_config: { profile: 'default', replicas: '2' } })).toEqual({
      target_template: BASIC,
      profile: 'baseline',
      replicas: 2,
    })
  })
})

describe('targetTemplatesOf', () => {
  it('reads the target templates the scenario format lists, as the New scenario form offers them', () => {
    const format: ScenarioSchema = { type: 'object', properties: { target_template: { type: 'string', enum: TEMPLATES } } }

    expect(targetTemplatesOf(format)).toEqual(TEMPLATES)
  })

  it('finds them through a reference, and is empty when the format lists none', () => {
    const referred: ScenarioSchema = {
      type: 'object',
      properties: { target_template: { $ref: '#/$defs/template' } },
      $defs: { template: { type: 'string', enum: [SSH] } },
    }

    expect(targetTemplatesOf(referred)).toEqual([SSH])
    expect(targetTemplatesOf({ type: 'object', properties: { target_template: { type: 'string' } } })).toEqual([])
    expect(targetTemplatesOf({ type: 'object' })).toEqual([])
  })
})

describe('describeSettings', () => {
  it('says the target template, the profile and how many targets', () => {
    expect(describeSettings(on({ target_template: SSH, profile: 'lab', replicas: 2 }))).toBe('linux-ssh, lab profile, 2 targets')
    expect(describeSettings(on({}))).toBe('linux-basic, baseline profile, 1 target')
  })
})

describe('describeRun', () => {
  it('puts the target template first, then the settings', () => {
    expect(describeRun({ target_template: SSH, environment_config: { profile: 'lab', replicas: '2' } })).toBe(
      'linux-ssh, lab profile, 2 targets',
    )
    expect(describeRun({ target_template: BASIC, environment_config: {} })).toBe('linux-basic, baseline profile, 1 target')
  })
})

describe('settingsKey', () => {
  it('is the same for settings that give the same environment, and differs with the target template', () => {
    expect(settingsKey(on({ profile: 'default' }))).toBe(settingsKey(on({ profile: 'baseline' })))
    expect(settingsKey(on({ target_template: SSH }))).not.toBe(settingsKey(on({})))
  })
})

describe('nextSettings', () => {
  it('offers the other profile on the same target template with the same number of targets first', () => {
    expect(nextSettings([on({})], TEMPLATES)).toEqual(on({ profile: 'lab' }))
    expect(nextSettings([on({ target_template: SSH, profile: 'lab', replicas: 3 })], TEMPLATES)).toEqual(
      on({ target_template: SSH, profile: 'baseline', replicas: 3 }),
    )
  })

  it('then the next target template with the same profile and number of targets', () => {
    expect(nextSettings([on({ replicas: 2 }), on({ profile: 'lab', replicas: 2 })], TEMPLATES)).toEqual(
      on({ target_template: SSH, profile: 'lab', replicas: 2 }),
    )
  })

  it('then the first number of targets not taken yet, on the same target template first', () => {
    expect(nextSettings([on({ replicas: 2 }), on({ profile: 'lab', replicas: 2 })])).toEqual(on({ replicas: 1 }))
    const everyTwo = TEMPLATES.flatMap((template) =>
      (['baseline', 'lab'] as const).map((profile) => on({ target_template: template, profile, replicas: 2 })),
    )
    expect(nextSettings(everyTwo, TEMPLATES)).toEqual(on({ target_template: SSH, replicas: 1 }))
  })

  it('keeps to the templates it has when no others are offered', () => {
    const everyOnBasic = (['baseline', 'lab'] as const).flatMap((profile) =>
      [1, 2, 3, 4, 5].map((replicas) => on({ profile, replicas })),
    )

    expect(nextSettings(everyOnBasic)).toBeNull()
    expect(nextSettings(everyOnBasic, TEMPLATES)).toEqual(on({ target_template: SSH, profile: 'lab', replicas: 5 }))
  })
})

describe('repeatedSettings', () => {
  it('names the first two settings that give the same environment', () => {
    expect(repeatedSettings([on({}), on({ profile: 'lab' })])).toBeNull()
    expect(repeatedSettings([on({ profile: 'lab', replicas: 2 }), on({}), on({ profile: 'lab', replicas: 2 })])).toEqual([1, 3])
  })

  it('counts default and baseline as the same profile', () => {
    expect(repeatedSettings([on({ profile: 'default' }), on({ profile: 'baseline' })])).toEqual([1, 2])
  })

  it('counts one profile and number of targets on two target templates as two environments', () => {
    expect(repeatedSettings([on({}), on({ target_template: SSH })])).toBeNull()
    expect(repeatedSettings([on({ target_template: SSH }), on({}), on({ target_template: SSH, profile: 'default' })])).toEqual([
      1, 3,
    ])
  })
})

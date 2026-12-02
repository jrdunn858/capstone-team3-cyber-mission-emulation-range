// Unit tests for the run settings Run with… chooses and the comparison of runs shows (5.8.3, 5.8.4,
// 5.8.1).
import { describe, expect, it } from 'vitest'

import { describeRun, describeSettings, nextSettings, repeatedSettings, settingsOf } from '@/utils/runSettings'

describe('settingsOf', () => {
  it("reads a scenario's or a run's profile and replicas, with baseline and 1 for what it leaves out", () => {
    expect(settingsOf({})).toEqual({ profile: 'baseline', replicas: 1 })
    expect(settingsOf({ profile: 'lab', replicas: '3', tool_image: 'alpine:3.20' })).toEqual({ profile: 'lab', replicas: 3 })
  })

  it('takes default as baseline, its other name', () => {
    expect(settingsOf({ profile: 'default', replicas: '2' })).toEqual({ profile: 'baseline', replicas: 2 })
  })
})

describe('describeSettings', () => {
  it('says the profile and how many targets', () => {
    expect(describeSettings({ profile: 'lab', replicas: 2 })).toBe('lab profile, 2 targets')
    expect(describeSettings({ profile: 'baseline', replicas: 1 })).toBe('baseline profile, 1 target')
  })
})

describe('describeRun', () => {
  it('puts the target template first, then the settings', () => {
    expect(describeRun({ target_template: 'linux-ssh', environment_config: { profile: 'lab', replicas: '2' } })).toBe(
      'linux-ssh, lab profile, 2 targets',
    )
    expect(describeRun({ target_template: 'linux-basic', environment_config: {} })).toBe(
      'linux-basic, baseline profile, 1 target',
    )
  })
})

describe('nextSettings', () => {
  it('offers the other profile with the same number of targets first', () => {
    expect(nextSettings([{ profile: 'baseline', replicas: 1 }])).toEqual({ profile: 'lab', replicas: 1 })
    expect(nextSettings([{ profile: 'lab', replicas: 3 }])).toEqual({ profile: 'baseline', replicas: 3 })
  })

  it('then the first number of targets not taken yet', () => {
    expect(nextSettings([{ profile: 'baseline', replicas: 2 }, { profile: 'lab', replicas: 2 }])).toEqual({
      profile: 'baseline',
      replicas: 1,
    })
  })

  it('offers nothing once every choice is taken', () => {
    const every = ['baseline', 'lab'].flatMap((profile) =>
      [1, 2, 3, 4, 5].map((replicas) => ({ profile: profile as 'baseline' | 'lab', replicas })),
    )
    expect(nextSettings(every)).toBeNull()
  })
})

describe('repeatedSettings', () => {
  it('names the first two settings that give the same environment', () => {
    expect(repeatedSettings([{ profile: 'baseline', replicas: 1 }, { profile: 'lab', replicas: 1 }])).toBeNull()
    expect(
      repeatedSettings([
        { profile: 'lab', replicas: 2 },
        { profile: 'baseline', replicas: 1 },
        { profile: 'lab', replicas: 2 },
      ]),
    ).toEqual([1, 3])
  })

  it('counts default and baseline as the same profile', () => {
    expect(repeatedSettings([{ profile: 'default', replicas: 1 }, { profile: 'baseline', replicas: 1 }])).toEqual([1, 2])
  })
})

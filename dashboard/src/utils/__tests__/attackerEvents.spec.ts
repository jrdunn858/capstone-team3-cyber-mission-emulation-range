// Unit tests for the event log's plain words for each kind of action (5.3.7).
import { describe, expect, it } from 'vitest'

import { actionText } from '@/utils/attackerEvents'

describe('actionText', () => {
  it("says what a run's steps are logged as in plain words", () => {
    expect(actionText('command_execution')).toBe('Ran a command')
  })

  it('has words for every kind of action the evaluation framework records', () => {
    // AttackerAction in backend/src/ocmer/services/attacker_events.py.
    const kinds = [
      'exploit_attempt',
      'command_execution',
      'network_connection',
      'file_read',
      'file_write',
      'credential_access',
      'privilege_escalation',
      'persistence_attempt',
      'data_transfer',
    ]

    for (const kind of kinds) {
      expect(actionText(kind), kind).not.toBe(kind)
      expect(actionText(kind), kind).not.toContain('_')
    }
  })

  it("shows a kind it doesn't know as the API names it", () => {
    expect(actionText('lateral_movement')).toBe('lateral_movement')
    expect(actionText('toString')).toBe('toString')
  })
})

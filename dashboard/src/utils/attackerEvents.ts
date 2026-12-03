// Plain words for the kinds of action in a run's event log (5.3.7).
//
// The API names each event's action by its code, such as command_execution: the kinds the evaluation
// framework records (Epic 4.4, backend/src/ocmer/services/attacker_events.py). The event log shows
// these words instead, and keeps the code on hover for anyone matching it with the API or the logs.

const ACTION_TEXT = new Map([
  ['exploit_attempt', 'Tried an exploit'],
  ['command_execution', 'Ran a command'],
  ['network_connection', 'Made a network connection'],
  ['file_read', 'Read a file'],
  ['file_write', 'Wrote a file'],
  ['credential_access', 'Accessed login details'],
  ['privilege_escalation', 'Gained more access'],
  ['persistence_attempt', 'Tried to keep its access'],
  ['data_transfer', 'Transferred data'],
])

/**
 * An event's action in plain words: "Ran a command" for command_execution. A kind this doesn't know,
 * such as one a later change adds, is shown as the API names it.
 */
export function actionText(action: string): string {
  return ACTION_TEXT.get(action) ?? action
}

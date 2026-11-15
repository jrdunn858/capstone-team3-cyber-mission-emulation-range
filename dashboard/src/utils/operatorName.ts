// The operator's name, remembered in this browser (tasks 5.4.2 and 5.5.3).
//
// The kill switch and the scenario review page record who acted. There are no user accounts yet, so
// the name is only what the operator typed. It's kept in this browser's storage, so it only has to
// be typed once for both. Browser storage can be unavailable (for example in private windows), and
// then both functions carry on without it.

/** Where the name is kept. The kill switch has used this key since 5.4.2. */
const STORAGE_KEY = 'ocmer.operatorName'

/** The longest name the API accepts (KillRequest.requested_by, and decided_by for a decision). */
export const OPERATOR_NAME_MAX = 100

/** The name last used in this browser, or an empty string when there is none. */
export function rememberedOperatorName(): string {
  try {
    return localStorage.getItem(STORAGE_KEY) ?? ''
  } catch {
    return ''
  }
}

/** Remember a name for next time. An empty name changes nothing. */
export function rememberOperatorName(name: string): void {
  const trimmed = name.trim()
  if (!trimmed) return
  try {
    localStorage.setItem(STORAGE_KEY, trimmed)
  } catch {
    // Not remembering the name is fine; the request still goes out.
  }
}

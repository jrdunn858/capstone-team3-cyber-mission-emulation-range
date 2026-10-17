// Display formatting shared by the dashboard pages: the runs list (5.2.3) and the run detail
// header (5.3.4) show the same times and durations, so they format them the same way here.
//
// The API sends timestamps as UTC ISO 8601 strings and durations in seconds (see api/types.ts).
// A null value means not started or not recorded, and is shown as EMPTY.

/** Shown in place of a value that doesn't exist yet, e.g. the start time of a pending run. */
export const EMPTY = '—'

// Medium date and short time in the viewer's own locale and time zone, e.g. "Oct 5, 2026, 10:02 AM".
const dateTimeFormat = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' })

// Time with seconds and no date, in the viewer's locale and time zone, e.g. "10:02:15 AM".
const timeFormat = new Intl.DateTimeFormat(undefined, { timeStyle: 'medium' })

/** Parse an ISO timestamp, or return null if it is missing or not a valid date. */
function parse(iso: string | null): Date | null {
  if (iso === null) return null
  const date = new Date(iso)
  return Number.isNaN(date.getTime()) ? null : date
}

/**
 * A timestamp in the viewer's local time, e.g. "Oct 5, 2026, 10:02 AM". Returns EMPTY for null,
 * and the original text if it isn't a valid date, so a bad value is visible rather than hidden.
 */
export function formatDateTime(iso: string | null): string {
  if (iso === null) return EMPTY
  const date = parse(iso)
  return date ? dateTimeFormat.format(date) : iso
}

/**
 * Just the local time of a timestamp, with seconds, e.g. "10:02:15 AM". Used where everything
 * shown is from the same run, such as the event log (5.3.7), so the date would only repeat.
 * Returns EMPTY for null, and the original text if it isn't a valid date.
 */
export function formatTime(iso: string | null): string {
  if (iso === null) return EMPTY
  const date = parse(iso)
  return date ? timeFormat.format(date) : iso
}

/**
 * The exact UTC time, e.g. "2026-10-05 14:02:11 UTC". Pages put it in a tooltip next to
 * formatDateTime so operators can match it against backend logs, which are in UTC. Returns
 * undefined for null or invalid values, which leaves the tooltip off.
 */
export function formatUtc(iso: string | null): string | undefined {
  const date = parse(iso)
  return date ? `${date.toISOString().slice(0, 19).replace('T', ' ')} UTC` : undefined
}

/**
 * A duration in seconds as hours, minutes and seconds, e.g. "12s", "4m 12s" or "1h 5m".
 * Hours drop the seconds, which don't matter at that length. Returns EMPTY for null.
 */
export function formatDuration(seconds: number | null): string {
  if (seconds === null) return EMPTY
  const total = Math.round(seconds)
  const h = Math.floor(total / 3600)
  const m = Math.floor((total % 3600) / 60)
  const s = total % 60
  if (h > 0) return `${h}h ${m}m`
  if (m > 0) return `${m}m ${s}s`
  return `${s}s`
}

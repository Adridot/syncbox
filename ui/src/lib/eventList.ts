/* The order of the events on the left. Pinned ones first, then the next gigs,
   the nearest on top, then the past ones, the latest on top, and at the end
   those nobody gave a date to, newest first. */

import type { EventSummary } from '../api/types'

const dayOf = (date: Date) =>
  [date.getFullYear(), date.getMonth() + 1, date.getDate()]
    .map((part) => String(part).padStart(2, '0'))
    .join('-')

export function orderEvents(events: EventSummary[], now = new Date()): EventSummary[] {
  // a night ends the next morning: its event stays on top until noon
  const today = dayOf(new Date(now.getTime() - 12 * 3600_000))
  const rank = ({ held_on: day }: EventSummary) => (!day ? 2 : day < today ? 1 : 0)
  return [...events].sort((a, b) => {
    const kind = rank(a)
    return (
      b.pinned - a.pinned ||
      kind - rank(b) ||
      (kind === 0 ? 1 : -1) * (a.held_on ?? '').localeCompare(b.held_on ?? '') ||
      b.id - a.id
    )
  })
}

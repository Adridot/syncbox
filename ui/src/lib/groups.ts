/* Every track of an event or of a followed playlist belongs to one group: the
   groups are the filters of the list, the sentence of its header and its line
   on the left. */

import type { EventSummary, EventTrack, LibraryTrack } from '../api/types'

export const GROUPS = ['choose', 'find', 'unchecked', 'ready', 'applied', 'left', 'ignored'] as const
export type Group = (typeof GROUPS)[number]
export type Counts = Record<Group, number>
export type GroupFilter = Group | 'all'

/** null = withdrawn from the event: the row only survives in the engine so
    that a file left on disk is not picked up again. */
export function groupOf(status: string): Group | null {
  switch (status) {
    case 'applied':
    case 'imported':
      return 'applied'
    case 'matched':
    case 'ready':
    case 'to_tag':
      return 'ready'
    case 'ambiguous':
    case 'conflict':
      return 'choose'
    case 'tags_unchecked':
    case 'missing_link':
      return 'unchecked'
    case 'removed_upstream':
    case 'removed_from_source':
      return 'left'
    case 'ignored':
      return 'ignored'
    case 'removed':
      return null
    default:
      return 'find'
  }
}

/** A followed track is done once its Rekordbox entry carries all its tags:
    being found in the collection is only half of the way. */
export function libraryStatus(track: LibraryTrack): string {
  if (track.status !== 'matched' && track.status !== 'imported') return track.status
  if (track.tag_status === 'missing_link') return 'missing_link'
  if (track.tag_status !== 'checked') return 'tags_unchecked'
  return track.missing_tags.length ? 'to_tag' : 'imported'
}

export function countGroups(byStatus: Record<string, number>): Counts {
  const counts = { choose: 0, find: 0, unchecked: 0, ready: 0, applied: 0, left: 0, ignored: 0 }
  for (const [status, n] of Object.entries(byStatus)) {
    const group = groupOf(status)
    if (group) counts[group] += n
  }
  return counts
}
export function countStatuses(statuses: string[]): Counts {
  const byStatus: Record<string, number> = {}
  for (const status of statuses) byStatus[status] = (byStatus[status] ?? 0) + 1
  return countGroups(byStatus)
}

/** What the list holds: neither set aside nor gone from the playlist. */
export const sizeOf = (counts: Counts) =>
  counts.choose + counts.find + counts.unchecked + counts.ready + counts.applied

export function inGroup(status: string, filter: GroupFilter): boolean {
  const group = groupOf(status)
  return filter === 'all' ? group !== null && group !== 'left' && group !== 'ignored' : group === filter
}

/** 11.2: additions made after an apply come first, then playlist order. */
export const eventTracks = (tracks: EventTrack[], filter: GroupFilter) =>
  tracks
    .filter((track) => inGroup(track.status, filter))
    .sort((a, b) => b.added_after_apply - a.added_after_apply || a.id - b.id)

const WORK = new Set<Group | null>(['choose', 'find', 'unchecked', 'ready'])

/** What is left to do first: most of a library never needs a look. */
export const libraryTracks = (tracks: LibraryTrack[], filter: GroupFilter) =>
  tracks
    .filter((track) => inGroup(libraryStatus(track), filter))
    .sort(
      (a, b) =>
        Number(WORK.has(groupOf(libraryStatus(b)))) - Number(WORK.has(groupOf(libraryStatus(a)))),
    )

export const wasApplied = (event: EventSummary) =>
  event.status === 'applied' || event.status === 'partially_applied'

/** `manual:` ids are events with no Spotify playlist behind them. */
export const followsPlaylist = (event: EventSummary) =>
  !event.spotify_playlist_id.startsWith('manual:')

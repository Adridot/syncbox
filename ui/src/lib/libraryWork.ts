/* What each track of a followed playlist waits for. Adding a tag needs little
   care, unless the tag itself looks wrong: those are told apart, and are never
   sent before the user settled it. */

import type { LibraryTrack, MissingEntry, Source } from '../api/types'
import type { AcquisitionState } from './acquisition'
import { type Work, type WorkRow, workOf } from './eventWork'
import { groupOf, libraryStatus } from './groups'
import { namesake } from './tags'

export type LibraryRow = WorkRow<LibraryTrack>

/** A playlist whose tag is probably a wrong setting. */
export interface Doubt {
  source: Source
  tag: string
  /** what most of these tracks carry already */
  instead: string
  /** the tracks waiting for `tag` */
  ids: number[]
}
/** Remembered by its own names, never by an address of Spotify. */
export const doubtKey = (source: Source, tag: string) => [source.id, source.created_at, tag].join(' ')

/** What the next apply adds: a downloaded file is not in the collection yet,
    and gets all its tags. */
export const tagsToAdd = (track: LibraryTrack) =>
  track.status === 'ready' ? track.tags : track.missing_tags

/** Fewer are quicker read than explained. */
const ENOUGH = 3

/** The tag is not the one the playlist is named after, few of its tracks carry
    it, and most of those that wait for it share another one. Seen on a real
    collection: a playlist RnB set to “Problème”, 41 tracks tagged “RnB”.
    ponytail: a rule on names and counts; a playlist whose tags overlap on
    purpose is asked about once, and the answer is kept */
export function doubtsOf(source: Source, tracks: LibraryTrack[], confirmed: string[]): Doubt[] {
  const checked = tracks.filter((track) => track.tag_status === 'checked')
  return source.tags.flatMap((tag) => {
    if (namesake(source.name, [{ name: tag, category: null }]) || confirmed.includes(doubtKey(source, tag)))
      return []
    const waiting = checked.filter((track) => track.missing_tags.includes(tag))
    const carriers = checked.filter((track) => track.current_tags.includes(tag)).length
    if (waiting.length < ENOUGH || carriers >= waiting.length) return []
    const shared = new Map<string, number>()
    for (const track of waiting)
      for (const other of track.current_tags) shared.set(other, (shared.get(other) ?? 0) + 1)
    const [instead, n] = [...shared].filter(([other]) => !source.tags.includes(other))
      .sort((a, b) => b[1] - a[1])[0] ?? ['', 0]
    if (n * 2 <= waiting.length) return []
    const ids = tracks
      .filter((track) => groupOf(libraryStatus(track)) === 'ready' && tagsToAdd(track).includes(tag))
      .map((track) => track.id)
    return [{ source, tag, instead, ids }]
  })
}

export function libraryWorkOf(track: LibraryTrack, lead?: MissingEntry, download?: AcquisitionState): Work {
  const status = libraryStatus(track)
  return groupOf(status) === 'unchecked' ? 'unchecked' : workOf({ status }, lead, download)
}

/** The more care it needs, the higher it is; what is done comes last. */
const LEVELS: Partial<Record<Work, number>> = { suspect: 0, ready: 2, applied: 3, left: 3, ignored: 3 }
const levelOf = (work: Work) => LEVELS[work] ?? 1
/** The place of each track, by its number. */
export const arranged = (rows: LibraryRow[]) =>
  new Map([...rows].sort((a, b) => levelOf(a.work) - levelOf(b.work)).map((row, place) => [row.id, place]))

/** Something is left to do with it. */
export const isPending = (work: Work) => levelOf(work) < 3
/** What can be ticked to act on several at once. */
export const pickable = ({ work }: LibraryRow) => !['busy', 'unknown', 'left', 'ignored'].includes(work)

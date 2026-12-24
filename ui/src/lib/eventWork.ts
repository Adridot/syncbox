/* What each track of a list waits for, and from there the one thing to do next.
   The rows, the figures, the filters and the button all read it here, so that
   they never disagree. The library adds its own reading of its tracks
   (libraryWork.ts). */

import type { EventTrack, MissingEntry } from '../api/types'
import type { IconName } from '../components/Icon.vue'
import { i18n } from '../i18n'
import type { AcquisitionState } from './acquisition'
import { groupOf } from './groups'
import { isDownloading } from './tracks'

/** In the order the filters show them. */
export const WORKS = [
  'unknown', 'failed', 'busy', 'get', 'suspect', 'choose', 'find', 'unchecked', 'ready', 'left', 'ignored',
] as const
/** get = Syncbox can download it, find = only the user can, unknown = its write
    to Rekordbox was cut short and is not checked yet. In the library only:
    suspect = the tag of its playlist looks wrong for it, unchecked = its tags
    could not be read */
export type Work = (typeof WORKS)[number] | 'applied'
/** changes = what the last reading of the Spotify playlist moved */
export type WorkFilter = Work | 'all' | 'changes'

/** The same icon and colour for the same work, on a row and in the figures. */
export const LOOKS: Record<Work, [icon: IconName, tone: string]> = {
  applied: ['check', 'dim'],
  unknown: ['alert', 'cue'],
  suspect: ['alert', 'cue'],
  unchecked: ['alert', 'cue'],
  choose: ['versions', 'cue'],
  failed: ['alert', 'stop'],
  busy: ['waiting', 'fetch'],
  get: ['download', 'fetch'],
  find: ['search', 'cue'],
  ready: ['ready', 'play'],
  left: ['alert', 'cue'],
  ignored: ['minus', 'dim'],
}

export interface WorkRow<Track> {
  id: number
  track: Track
  work: Work
  /** its place in the set; null for the tracks set aside or gone */
  n: number | null
}
export type EventRow = WorkRow<EventTrack>

/** Trying again would give the same answer: another edition has to be found. */
const FINAL = /NonStreamable|is_not_full_track|(isrc|track)_not_resolved|missing_isrc|item_unavailable/

export function workOf(track: { status: string }, lead?: MissingEntry, download?: AcquisitionState): Work {
  const group = groupOf(track.status)
  if (group !== 'find') return group === 'unchecked' || !group ? 'find' : group
  if (isDownloading(download)) return 'busy'
  const failed = download?.phase === 'failed' || track.status === 'acquisition_failed'
  if (!lead?.acquisition?.available || (failed && FINAL.test(download?.error ?? ''))) return 'find'
  return failed ? 'failed' : 'get'
}

/** What a row is called: the version the user chose, else what was asked for.
    An automatic match keeps the name of the request, before and after it is
    applied; its file is named in the panel and in the review. */
export function shownAs(track: EventTrack): Pick<EventTrack, 'title' | 'artist' | 'duration_ms'> {
  const chosen = track.chosen_content_id ? track.matched_version : null
  return {
    title: chosen?.title || track.title,
    artist: chosen?.artist || track.artist,
    duration_ms: (chosen ?? track).duration_ms,
  }
}

/** The downloads of an event, in the order of the set, until they are written
    to Rekordbox or settled another way. */
export const downloadsOf = (rows: EventRow[], stateOf: (track: EventTrack) => AcquisitionState | undefined) =>
  rows.filter(({ track, work }) => {
    const phase = stateOf(track)?.phase
    if (track.status === 'ready') return phase === 'downloaded'
    return work === 'busy' || work === 'failed' || (work === 'find' && phase === 'failed')
  })

/** What can be ticked to be taken out: not a track something is happening to,
    nor one already set aside. */
export const removable = ({ work }: { work: Work }) => work !== 'busy' && work !== 'unknown' && work !== 'ignored'

export const inSet = ({ work }: { work: Work }) => work !== 'left' && work !== 'ignored'

const plain = (text: string) => text.normalize('NFD').replace(/\p{M}/gu, '').toLowerCase()

/** `query` is a number, a title or an artist, with or without its accents. */
export function visibleRows<Track extends Pick<EventTrack, 'title' | 'artist' | 'matched_version'>>(
  rows: WorkRow<Track>[],
  filter: WorkFilter,
  query: string,
  changes?: Map<number, unknown>,
): WorkRow<Track>[] {
  const words = plain(query).trim()
  return rows.filter(
    (row) =>
      (filter === 'all' ? inSet(row) : filter === 'changes' ? changes?.has(row.id) : row.work === filter) &&
      (!words ||
        (row.n !== null && (words === String(row.n) || words === `#${row.n}`)) ||
        plain([row.track.title, row.track.artist, row.track.matched_version?.title,
          row.track.matched_version?.artist].join(' ')).includes(words)),
  )
}

export interface NextAction<Row = EventRow> {
  kind: 'failed' | 'get' | 'choose' | 'ready' | 'find'
  /** how many wait for it, even when `rows` holds only the first one */
  n: number
  rows: Row[]
}
export const NEXT_ICONS: Record<NextAction['kind'], IconName> = {
  failed: 'refresh',
  get: 'download',
  choose: 'versions',
  ready: 'review',
  find: 'search',
}

/** One thing at a time. What runs on its own is started first; writing comes
    once nothing else can be settled in Syncbox. null = nothing to press. */
export function nextAction<Row extends { work: Work }>(rows: Row[]): NextAction<Row> | null {
  const of = (work: Work) => rows.filter((row) => row.work === work)
  const busy = of('busy').length > 0
  for (const kind of ['failed', 'get', 'choose', 'ready', 'find'] as const) {
    const waiting = of(kind)
    if (!waiting.length || (kind === 'get' && busy) || (kind === 'ready' && busy)) continue
    // one title at a time where the user has to look at it
    return { kind, n: waiting.length, rows: kind === 'choose' || kind === 'find' ? [waiting[0]] : waiting }
  }
  return null
}

/** What the button of the next thing says. */
export function nextLabel<Track extends { title: string | null }>(
  { kind, n, rows }: NextAction<{ track: Track }>,
  leadFor: (track: Track) => MissingEntry,
): string {
  const { t } = i18n.global
  const named = { n, title: rows[0].track.title || t('track.untitled') }
  const deezer = kind === 'get' && rows.every(({ track }) => leadFor(track).acquisition?.provider === 'deezer')
  return t(deezer ? 'next.getDeezer' : `next.${kind}`, named, n)
}

/** How many rows wait for each thing. */
export function tallyOf(rows: Array<{ work: Work }>): Partial<Record<Work, number>> {
  const by: Partial<Record<Work, number>> = {}
  for (const { work } of rows) by[work] = (by[work] ?? 0) + 1
  return by
}

/** Where a key leads in a list, from the row the keyboard is on. */
export function stepTo(event: KeyboardEvent, at: number, last: number): number | undefined {
  if (event.metaKey || event.ctrlKey || event.altKey || last < 0) return undefined
  return { ArrowDown: Math.min(at + 1, last), ArrowUp: Math.max(at - 1, 0), Home: 0, End: last }[event.key]
}

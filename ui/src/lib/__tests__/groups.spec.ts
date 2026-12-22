import { expect, test } from 'vitest'

import { eventTrack, libraryTrack } from '../../__tests__/engine'
import {
  GROUPS,
  countGroups,
  countStatuses,
  eventTracks,
  inGroup,
  libraryStatus,
  libraryTracks,
  sizeOf,
} from '../groups'

const STATUSES = [
  'matched',
  'ready',
  'applied',
  'missing',
  'acquisition_failed',
  'ambiguous',
  // decided: they count for nothing until the user looks at them
  'ignored',
  'removed_upstream',
  // withdrawn: the engine alone still needs the row
  'removed',
]
const TRACKS = STATUSES.map((status, index) => eventTrack({ id: index + 1, status }))
const ids = (tracks: Array<{ id: number }>) => tracks.map((track) => track.id)

test('every status falls in one group, and the total is what the event holds', () => {
  const counts = countStatuses(STATUSES)
  expect(counts).toEqual({ choose: 1, find: 2, unchecked: 0, ready: 2, applied: 1, left: 1, ignored: 1 })
  expect(sizeOf(counts)).toBe(6)
  // the list of events gets its figures from the engine, by status
  expect(countGroups(Object.fromEntries(STATUSES.map((status) => [status, 1])))).toEqual(counts)
  // a status this version does not know is work to look at, not a lost track
  expect(countStatuses(['from_a_later_version']).find).toBe(1)
})

test('a filter shows its group and nothing else; "all" leaves out what was decided', () => {
  expect(ids(eventTracks(TRACKS, 'all'))).toEqual([1, 2, 3, 4, 5, 6])
  expect(ids(eventTracks(TRACKS, 'find'))).toEqual([4, 5])
  expect(ids(eventTracks(TRACKS, 'ignored'))).toEqual([7])
  expect(ids(eventTracks(TRACKS, 'left'))).toEqual([8])
  for (const filter of [...GROUPS, 'all' as const])
    expect(inGroup('removed', filter), filter).toBe(false)
})

test('tracks added after an apply come first, then the order of the playlist', () => {
  const tracks = [
    eventTrack({ id: 1, status: 'applied' }),
    eventTrack({ id: 2, added_after_apply: 1 }),
    eventTrack({ id: 3 }),
  ]
  expect(ids(eventTracks(tracks, 'all'))).toEqual([2, 1, 3])
})

test('a followed track is done once Rekordbox has its tags, not when it is found', () => {
  const done = libraryTrack({ id: 1, tags: ['House'] })
  const tagged = libraryTrack({ id: 2, tags: ['House'], missing_tags: ['House'] })
  const lost = libraryTrack({ id: 3, status: 'missing' })
  expect([done, tagged, lost].map(libraryStatus)).toEqual(['imported', 'to_tag', 'missing'])
  // what is left to do comes first, most of a library never needs a look
  expect(ids(libraryTracks([done, tagged, lost], 'all'))).toEqual([2, 3, 1])
  expect(ids(libraryTracks([done, tagged, lost], 'ready'))).toEqual([2])
})

test('only checked links count as applied or ready to tag', () => {
  const tracks = [
    libraryTrack({ id: 1, status: 'imported', tag_status: 'unavailable' }),
    libraryTrack({ id: 2, status: 'matched', tag_status: 'missing_link' }),
  ]
  expect(tracks.map(libraryStatus)).toEqual(['tags_unchecked', 'missing_link'])
  expect(ids(libraryTracks(tracks, 'unchecked'))).toEqual([1, 2])
  for (const group of ['applied', 'ready', 'find'] as const)
    expect(libraryTracks(tracks, group)).toHaveLength(0)
  expect(sizeOf(countStatuses(tracks.map(libraryStatus)))).toBe(2)
})

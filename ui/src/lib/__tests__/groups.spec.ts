import { expect, test } from 'vitest'

import { eventTrack, libraryTrack } from '../../__tests__/engine'
import {
  GROUPS,
  type GroupFilter,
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
  const shown = (filter: GroupFilter) => STATUSES.filter((status) => inGroup(status, filter))
  expect(shown('all')).toEqual(STATUSES.slice(0, 6))
  expect(shown('find')).toEqual(['missing', 'acquisition_failed'])
  expect(shown('ignored')).toEqual(['ignored'])
  expect(shown('left')).toEqual(['removed_upstream'])
  for (const filter of [...GROUPS, 'all' as const])
    expect(inGroup('removed', filter), filter).toBe(false)
})

test('the set keeps its order, whatever was added or applied since', () => {
  const tracks = [
    eventTrack({ id: 3 }),
    eventTrack({ id: 2, added_after_apply: 1 }),
    eventTrack({ id: 1, status: 'applied' }),
    eventTrack({ id: 4, status: 'removed' }),
  ]
  expect(ids(eventTracks(tracks))).toEqual([1, 2, 3])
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

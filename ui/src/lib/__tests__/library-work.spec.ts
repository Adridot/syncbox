import { expect, test } from 'vitest'

import { libraryTrack } from '../../__tests__/engine'
import type { LibraryTrack, Source } from '../../api/types'
import { arranged, doubtKey, doubtsOf, libraryWorkOf } from '../libraryWork'

const source = (name: string, ...tags: string[]) =>
  ({ id: 1, name, tags, created_at: '2026-08-01 10:00:00' }) as Source
const waiting = (n: number, tag: string, ...current_tags: string[]) =>
  Array.from({ length: n }, (_, i) =>
    libraryTrack({ id: 100 + i, tags: [tag], missing_tags: [tag], current_tags }))
const tagged = (n: number, ...tags: string[]) =>
  Array.from({ length: n }, (_, i) => libraryTrack({ id: 500 + i, tags, current_tags: tags }))
const doubt = (of: Source, tracks: LibraryTrack[], ...confirmed: string[]) =>
  doubtsOf(of, tracks, confirmed).map(({ tag, instead, ids }) => [tag, instead, ids.length])

test('the case it was made for: a playlist RnB set to “Problème”, its tracks tagged RnB', () => {
  const rnb = source('RnB', 'Problème')
  const file = libraryTrack({ id: 9, status: 'ready', content_id: null, tags: ['Problème'] })
  const tracks = [...waiting(41, 'Problème', 'RnB'), ...tagged(2, 'Problème'), file]
  // a file that waits for the same tag waits for the same answer
  expect(doubt(rnb, tracks)).toEqual([['Problème', 'RnB', 42]])
  expect(doubt(rnb, tracks, doubtKey(rnb, 'Problème'))).toEqual([])
})

test('an ordinary addition is not questioned', () => {
  const house = waiting(11, 'Disco Club', 'House')
  // the tag bears the name of the playlist
  expect(doubt(source('Disco Club', 'Disco Club'), house)).toEqual([])
  expect(doubt(source('disco club ', 'Disco Club'), house)).toEqual([])
  // most of its tracks have it already
  expect(doubt(source('Warm', 'Disco Club'), [...house, ...tagged(11, 'Disco Club')])).toEqual([])
  // they share nothing, or only another tag of the same playlist
  expect(doubt(source('Warm', 'Disco Club'), waiting(11, 'Disco Club'))).toEqual([])
  expect(doubt(source('Warm', 'Disco Club', 'House'), house)).toEqual([])
  // two tracks are quicker to look at than a question
  expect(doubt(source('Warm', 'Disco Club'), house.slice(0, 2))).toEqual([])
  // tags that could not be read prove nothing
  expect(doubt(source('Warm', 'Disco Club'),
    house.map((track) => ({ ...track, tag_status: 'unavailable' as const })))).toEqual([])
})

test('what needs most care comes first, and a list keeps its order inside a level', () => {
  const row = (id: number, work: Parameters<typeof arranged>[0][number]['work']) =>
    ({ id, work, n: null, track: libraryTrack({ id }) })
  const places = arranged([row(1, 'applied'), row(2, 'ready'), row(3, 'find'), row(4, 'suspect'), row(5, 'get')])
  expect([...places.keys()]).toEqual([4, 3, 5, 2, 1])
})

test('tags that could not be read are neither applied nor ready, and nothing to download', () => {
  expect(libraryWorkOf(libraryTrack({ status: 'imported', tag_status: 'unavailable' }))).toBe('unchecked')
  expect(libraryWorkOf(libraryTrack({ tag_status: 'missing_link' }))).toBe('unchecked')
  expect(libraryWorkOf(libraryTrack({ tags: ['House'], missing_tags: ['House'] }))).toBe('ready')
  expect(libraryWorkOf(libraryTrack({ status: 'removed_from_source' }))).toBe('left')
  expect(libraryWorkOf(libraryTrack({ status: 'missing' }))).toBe('find')
})

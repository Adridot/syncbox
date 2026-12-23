import { expect, test } from 'vitest'

import { libraryTrack } from '../../__tests__/engine'
import type { LibraryTrack, Source } from '../../api/types'
import { arranged, doubtKey, doubtText, doubtsOf, libraryWorkOf, unprovenOf } from '../libraryWork'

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
  // most of them have to share it: five of eleven are not most, six are
  const mixed = (n: number) => [...waiting(n, 'Disco Club', 'House'), ...waiting(11 - n, 'Disco Club')]
  expect(doubt(source('Warm', 'Disco Club'), mixed(5))).toEqual([])
  expect(doubt(source('Warm', 'Disco Club'), mixed(6))).toEqual([['Disco Club', 'House', 11]])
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

test('a doubt already told stays as long as a track waits for the tag', () => {
  const rnb = source('RnB', 'Problème')
  const raised = { [doubtKey(rnb, 'Problème')]: 'RnB' }
  const file = libraryTrack({ id: 9, status: 'ready', content_id: null, tags: ['Problème'] })
  const told = (tracks: LibraryTrack[], ...confirmed: string[]) => doubtsOf(rnb, tracks, confirmed, raised)
  expect(told(waiting(1, 'Problème', 'RnB'))).toMatchObject([{ instead: 'RnB', shared: 1 }])
  expect(told([file])).toMatchObject([{ ids: [9], shared: 0 }])
  expect(told(tagged(5, 'Problème'))).toEqual([])
  expect(told([file], doubtKey(rnb, 'Problème'))).toEqual([])
  // the shared tag was added to the playlist too: it is no alternative any more
  expect(doubtsOf(source('RnB', 'Problème', 'RnB'), [file], [], raised)).toEqual([])
})

test('the question counts only the tags that were read', () => {
  const rnb = source('RnB', 'Problème')
  const files = Array.from({ length: 10 }, (_, i) =>
    libraryTrack({ id: 900 + i, status: 'ready', content_id: null, tags: ['Problème'] }))
  const [asked] = doubtsOf(rnb, [...waiting(3, 'Problème', 'RnB'), ...files], [])
  expect(doubtText(asked)).toContain('13 tracks are waiting')
  expect(doubtText(asked)).toContain('3 of them already have “RnB”')
  expect(doubtText({ ...asked, shared: 0 })).not.toContain('already')
})

test('a file is vouched for by its playlist only once the collection was read', () => {
  const unread = waiting(3, 'Problème', 'RnB').map((track) => ({ ...track, tag_status: 'unavailable' as const }))
  const file = libraryTrack({ id: 9, status: 'ready', content_id: null, tags: ['Problème'] })
  const rnb = source('RnB', 'Problème')
  expect(unprovenOf(rnb, [...unread, file], [])).toEqual([9])
  expect(unprovenOf(rnb, [...unread, ...tagged(2, 'Problème'), file], [])).toEqual([9])
  expect(unprovenOf(rnb, [...unread, ...tagged(3, 'Problème'), file], [])).toEqual([]) // read well enough
  expect(unprovenOf(rnb, [...unread, file], [doubtKey(rnb, 'Problème')])).toEqual([])
  expect(unprovenOf(source('Problème', 'Problème'), [...unread, file], [])).toEqual([])
  expect(unprovenOf(rnb, [...unread, { ...file, tags: ['RnB'] }], [])).toEqual([]) // chosen by hand
  expect(unprovenOf(rnb, [...unread.slice(1), file], [])).toEqual([]) // too few to ever ask
})

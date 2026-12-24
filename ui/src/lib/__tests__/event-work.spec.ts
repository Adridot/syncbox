import { expect, test } from 'vitest'

import nights from '../../../../sidecar/tests/demo/nights.json'
import { event, eventTrack } from '../../__tests__/engine'
import type { MissingEntry } from '../../api/types'
import { i18n } from '../../i18n'
import type { AcquisitionState } from '../acquisition'
import { orderEvents } from '../eventList'
import { type EventRow, type Work, nextAction, nextLabel, shownAs, visibleRows, workOf } from '../eventWork'

const lead = (available: boolean) => ({ acquisition: { provider: 'deezer', available } }) as MissingEntry
const work = (status: string, available = false, download?: AcquisitionState) =>
  workOf(eventTrack({ status }), lead(available), download)
const rows = (...works: Work[]): EventRow[] =>
  works.map((one, index) => ({ id: index + 1, n: index + 1, work: one, track: eventTrack() }))
const kind = (...works: Work[]) => nextAction(rows(...works))?.kind

test('a missing track is downloaded, tried again, or left to the user', () => {
  expect(work('missing', true)).toBe('get')
  expect(work('missing')).toBe('find')
  expect(work('missing', true, { phase: 'running' })).toBe('busy')
  expect(work('acquisition_failed', true, { phase: 'failed', error: 'operation_timeout' })).toBe('failed')
  // the same answer would come back: another edition has to be found
  expect(work('acquisition_failed', true, { phase: 'failed', error: 'streamrip_NonStreamableError: x' })).toBe('find')
  // a file that came another way since: the old failure does not matter
  expect(work('ready', true, { phase: 'failed', error: 'operation_timeout' })).toBe('ready')
})

test('one next thing to do: what failed, what runs alone, what to choose, then the writing', () => {
  expect(kind('applied', 'ready', 'choose', 'get', 'failed')).toBe('failed')
  expect(kind('ready', 'choose', 'get')).toBe('get')
  expect(kind('ready', 'choose', 'get', 'busy')).toBe('choose')
  expect(kind('find', 'ready')).toBe('ready')
  // a review while tracks still arrive would be out of date at once
  expect(kind('ready', 'busy')).toBeUndefined()
  expect(kind('applied', 'left', 'ignored')).toBeUndefined()
  // choosing and finding are done one track at a time, a batch as a whole
  expect(nextAction(rows('choose', 'choose'))!.rows).toHaveLength(1)
  expect(nextAction(rows('ready', 'ready'))!.rows).toHaveLength(2)
})

test('the button counts what waits for the user, and still opens the first one', () => {
  const says = (...works: Work[]) => {
    const action = nextAction(rows(...works))!
    expect(action.rows).toHaveLength(1)
    return nextLabel(action, () => ({}) as MissingEntry)
  }
  const { locale } = i18n.global
  const before = locale.value
  locale.value = 'fr'
  expect(says('find', 'applied')).toBe('Trouver 1 titre manquant')
  expect(says('find', 'find', 'find')).toBe('Trouver 3 titres manquants')
  expect(says('choose', 'find')).toBe('Choisir la version de 1 titre')
  expect(says('choose', 'choose')).toBe('Choisir la version de 2 titres')
  locale.value = 'en'
  expect(says('find')).toBe('Find 1 missing track')
  expect(says('find', 'find')).toBe('Find 2 missing tracks')
  expect(says('choose', 'choose')).toBe('Pick a version for 2 tracks')
  locale.value = before
})

test('the demo night: Mirage is found by its title, its artist or its number', () => {
  const [maud] = nights.events
  const set: EventRow[] = maud.tracks.map(([title, artist, , status], index) => ({
    id: index + 1,
    n: index + 1,
    work: status === 'applied' ? 'applied' : 'choose',
    track: eventTrack({ title: String(title), artist: String(artist) }),
  }))
  expect(set).toHaveLength(41)
  const found = (query: string) => visibleRows(set, 'all', query).map((row) => row.n)
  expect(found('mirage')).toEqual([38])
  expect(found('38')).toEqual([38])
  expect(found('#38')).toEqual([38])
  expect(found('#3')).toEqual([3])
  expect(found('NÓRA')).toContain(38)
  expect(visibleRows(set, 'choose', '').map((row) => row.n)).toEqual([38])
})

test('events: pinned, then the nearest gig, then the past ones, then those without a date', () => {
  const on = (id: number, held_on: string | null, pinned = 0) => event({ id, held_on, pinned })
  const list = [
    on(1, null), on(2, '2026-11-01'), on(3, '2026-12-31'), on(4, '2026-12-23'),
    on(5, '2026-12-01'), on(6, null), on(7, null, 1), on(8, '2027-06-01', 1),
  ]
  const ids = (now: string) => orderEvents(list, new Date(now)).map((one) => one.id)
  expect(ids('2026-12-22T18:00:00')).toEqual([8, 7, 4, 3, 5, 2, 6, 1])
  // still that night at 4 in the morning; the next one leads after noon
  expect(ids('2026-12-24T04:00:00')).toEqual([8, 7, 4, 3, 5, 2, 6, 1])
  expect(ids('2026-12-24T13:00:00')).toEqual([8, 7, 3, 4, 5, 2, 6, 1])
})

test('sending an event renames no row: only a version picked by the user shows its own name', () => {
  const file = { title: 'Mirage (Radio Edit)', artist: 'Nora Venn', duration_ms: 268_000 }
  const asked = { title: 'Mirage', artist: 'N. Venn', duration_ms: 267_000 }
  // the engine names the file of an automatic match until it is applied
  expect(shownAs(eventTrack({ ...asked, status: 'matched', matched_version: file }))).toEqual(asked)
  expect(shownAs(eventTrack({ ...asked, status: 'applied', matched_version: null }))).toEqual(asked)
  for (const status of ['matched', 'applied'])
    expect(shownAs(eventTrack({ ...asked, status, chosen_content_id: '7', matched_version: file }))).toEqual(file)
  // the collection could not be read
  expect(shownAs(eventTrack({ ...asked, chosen_content_id: '7', matched_version: null }))).toEqual(asked)
})

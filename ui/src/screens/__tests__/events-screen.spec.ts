import { flushPromises } from '@vue/test-utils'
import { afterEach, expect, test, vi } from 'vitest'

import {
  type Shown,
  button,
  event,
  eventTrack,
  press,
  refuse,
  show,
  stubEngine,
} from '../../__tests__/engine'
import type { EventSummary, EventTrack } from '../../api/types'
import { useStatusStore } from '../../stores/status'
import EventsScreen from '../EventsScreen.vue'

const openedFolder = vi.hoisted(() => vi.fn())
vi.mock('../../shell', async (original) => ({
  ...(await original<typeof import('../../shell')>()),
  revealInFolder: openedFolder,
}))
afterEach(() => vi.unstubAllGlobals())

type State = { event: EventSummary; tracks: EventTrack[] }

/** The screen on one event, over an engine that remembers what it is told. */
async function open(
  tracks: EventTrack[],
  over: Partial<EventSummary> = {},
  routes: (state: State) => Parameters<typeof stubEngine>[0] = () => ({}),
) {
  const state = { event: event(over), tracks }
  const summary = () => {
    const counts: Record<string, number> = {}
    for (const { status } of state.tracks) counts[status] = (counts[status] ?? 0) + 1
    return { ...state.event, counts }
  }
  const detail = () => ({ ...summary(), tracks: state.tracks })
  const calls = stubEngine({
    'GET /api/events': () => ({ events: [summary()] }),
    'GET /api/events/1': detail,
    'POST /api/events/1/match': detail,
    'POST /api/events/1/claim': { claimed: [] },
    'GET /api/events/1/link-imports': { imports: [] },
    'GET /api/missing/event': { entries: [] },
    ...routes(state),
  })
  const wrapper = await show(EventsScreen)
  return { wrapper, calls, state }
}
const titles = (wrapper: Shown) =>
  wrapper.findAll('.v-rows .row').map((row) => row.get('.title-line').text())
const notice = (wrapper: Shown) => wrapper.get('.notice').text()
const setStatus = (state: State, id: number, status: string) =>
  (state.tracks = state.tracks.map((track) => (track.id === id ? { ...track, status } : track)))

test('each event says what is left to do in it; the newest one is open', async () => {
  stubEngine({
    'GET /api/events': {
      events: [
        event({ id: 1, name: 'Done', counts: { applied: 3, ignored: 1 } }),
        event({ id: 2, name: 'Empty' }),
        event({ id: 3, name: 'Next', counts: { missing: 2, ambiguous: 1, ready: 4, removed_upstream: 1 } }),
      ],
    },
    'GET /api/events/3': { tracks: [] },
    'GET /api/events/3/link-imports': { imports: [] },
    'POST /api/events/3/claim': { claimed: [] },
  })
  const wrapper = await show(EventsScreen)
  const items = wrapper.findAll('.split-item')
  expect(items.map((item) => item.get('.state').text())).toEqual([
    '2 to find, 1 version to pick, 4 to apply, 1 left the playlist',
    'No tracks yet',
    '3 tracks, all in Rekordbox',
  ])
  expect(items.map((item) => item.get('.state').classes('cue'))).toEqual([true, false, false])
  expect(wrapper.get('h1').text()).toBe('Next')
})

test('an event is applied with its exact figures, and only with Rekordbox closed', async () => {
  const { wrapper, calls } = await open([
    eventTrack({ id: 1, status: 'ready' }),
    eventTrack({ id: 2, status: 'matched' }),
    eventTrack({ id: 3, status: 'missing' }),
  ])
  const status = useStatusStore()
  status.rbOpen = true
  await flushPromises()
  expect(button(wrapper, 'Quit Rekordbox to apply')!.attributes('disabled')).toBeDefined()
  status.rbOpen = false
  await flushPromises()

  await press(wrapper, 'Apply 2 to Rekordbox')
  expect(wrapper.get('.modal').text()).toContain('2 tracks get the tag of the event.')
  expect(wrapper.get('.modal').text()).toContain('1 track is not ready and stays out.')
  await wrapper.get('.modal .btn-play').trigger('click')
  await flushPromises()
  expect(calls.some((call) => call.path === '/api/events/1/apply')).toBe(true)
  expect(notice(wrapper)).toBe('2 tracks are in Rekordbox, in the playlist “Summer Set”.')
})

test('an event already applied is applied again, not from scratch', async () => {
  const { wrapper, calls } = await open([eventTrack()], { status: 'partially_applied' })
  await press(wrapper, 'Apply 1 to Rekordbox')
  await wrapper.get('.modal .btn-play').trigger('click')
  await flushPromises()
  expect(calls.some((call) => call.path === '/api/events/1/reapply')).toBe(true)
})

test('the collection is searched by itself: on opening, then when Rekordbox quits', async () => {
  const { wrapper, calls, state } = await open([eventTrack({ status: 'missing' })])
  const searches = () => calls.filter((call) => call.path === '/api/events/1/match').length
  expect(searches()).toBe(1)

  const status = useStatusStore()
  status.rbOpen = true
  await flushPromises()
  setStatus(state, 1, 'matched')
  status.rbOpen = false
  await flushPromises()
  expect(searches()).toBe(2)
  expect(button(wrapper, 'Apply 1 to Rekordbox')).toBeDefined()
})

test('a file dropped in the folder is picked up on return, and says if it was useless', async () => {
  let dropped = false
  const { wrapper, state } = await open([], {}, (state) => ({
    'POST /api/events/1/claim': () => {
      if (!dropped) return { claimed: [] }
      const owned = { status: 'matched', adopted: true, duplicates_collection: true }
      state.tracks = [
        eventTrack({ id: 1, title: 'a.mp3', artist: null, ...owned }),
        eventTrack({ id: 2, title: 'b.mp3', ...owned, duplicate_title: 'Via Con Me', duplicate_artist: 'Paolo Conte' }),
      ]
      return { claimed: state.tracks }
    },
  }))
  await press(wrapper, 'Add files from a folder…')
  expect(openedFolder).toHaveBeenCalledWith(`${state.event.staging_dir}/audio`)
  window.dispatchEvent(new Event('focus'))
  await flushPromises()
  expect(wrapper.find('.notice').exists()).toBe(false) // nothing there yet: nothing to say

  dropped = true
  window.dispatchEvent(new Event('focus'))
  await flushPromises()
  expect(notice(wrapper)).toBe('2 files from the folder added.')
  const notes = wrapper.findAll('.row-note').map((note) => note.text())
  // the entry is not always known: the name of the file stands in for it
  expect(notes[0]).toContain('already have this one in Rekordbox: a.mp3.')
  expect(notes[1]).toContain('already have this one in Rekordbox: Paolo Conte - Via Con Me.')
  wrapper.unmount()
})

test('a track set aside shows nowhere but under its filter, where it can come back', async () => {
  const { wrapper } = await open(
    [eventTrack({ id: 1, title: 'Kept' }), eventTrack({ id: 2, title: 'Refused', status: 'ignored' })],
    {},
    (state) => ({ 'POST /api/events/1/tracks/2/restore': () => setStatus(state, 2, 'ready') }),
  )
  expect(titles(wrapper)).toEqual(['Kept'])
  expect(button(wrapper, 'All')!.text()).toBe('All 1')

  await press(wrapper, 'Set aside')
  expect(titles(wrapper)).toEqual(['Refused'])
  await press(wrapper, 'Put back')
  // the filter is empty now: it goes away, and the whole list is back
  expect(button(wrapper, 'Set aside')).toBeUndefined()
  expect(titles(wrapper)).toEqual(['Kept', 'Refused'])
})

test('reading the playlist again says what changed, or that nothing did', async () => {
  let changes = { added: 2, updated: 5, removed: 1 }
  const { wrapper } = await open([eventTrack()], {}, () => ({
    'POST /api/events/1/refresh': () => changes,
  }))
  await press(wrapper, 'Read the Spotify playlist again')
  expect(notice(wrapper)).toBe('Playlist read again: 2 new, 1 gone.')
  changes = { added: 0, updated: 0, removed: 0 }
  await press(wrapper, 'Read the Spotify playlist again')
  expect(notice(wrapper)).toBe('The playlist has not changed.')

  const manual = await open([eventTrack()], { spotify_playlist_id: 'manual:1' })
  expect(button(manual.wrapper, 'Read the Spotify playlist again')).toBeUndefined()
})

test('a refusal says why, in the words of the app', async () => {
  const { wrapper } = await open([eventTrack()], {}, () => ({
    'POST /api/events/1/refresh': () => refuse(404, 'spotify_api_error', { status_code: 404 }),
  }))
  await press(wrapper, 'Read the Spotify playlist again')
  expect(wrapper.get('[role="alert"]').text()).toContain('Spotify refuses to open this playlist.')
})

test('a track that left the playlist waits for a decision: keep it, or take it out', async () => {
  const left = { status: 'removed_upstream', prior_status: 'applied' }
  const { wrapper, calls } = await open(
    [
      eventTrack({ id: 1, title: 'Still There', status: 'applied' }),
      eventTrack({ id: 2, title: 'Gone One', ...left }),
      eventTrack({ id: 3, title: 'Gone Two', ...left }),
      eventTrack({ id: 4, title: 'Gone Three', ...left }),
      eventTrack({ id: 5, title: 'Withdrawn', status: 'removed' }),
    ],
    { status: 'applied' },
    (state) => ({
      'POST /api/events/1/tracks/2/keep': () => setStatus(state, 2, 'applied'),
      'POST /api/events/1/tracks/remove': ({ dry_run, track_ids }) => {
        if (!dry_run) for (const id of track_ids) setStatus(state, id, 'removed')
        return { needs_rekordbox: true, tracks: [], expected_file_deletions: [] }
      },
    }),
  )
  // counted apart: neither in the list nor in its total
  expect(titles(wrapper)).toEqual(['Still There'])
  expect(wrapper.get('.split-item .state').text()).toBe('3 left the playlist')

  await press(wrapper, 'Left the playlist')
  expect(titles(wrapper)).toEqual(['Gone One', 'Gone Two', 'Gone Three'])
  await press(wrapper, 'Keep')
  expect(titles(wrapper)).toEqual(['Gone Two', 'Gone Three'])

  await press(wrapper, 'Remove 2 tracks…')
  expect(calls.at(-1)!.body).toEqual({ track_ids: [3, 4], dry_run: true })
  await wrapper.get('.modal .btn-danger').trigger('click')
  await flushPromises()
  expect(notice(wrapper)).toBe('2 tracks removed from the event.')
  expect(button(wrapper, 'Left the playlist')).toBeUndefined()
  expect(titles(wrapper)).toEqual(['Still There', 'Gone One'])
  expect(wrapper.text()).not.toContain('Withdrawn')
})

test('a track never written to Rekordbox leaves at once; one that was asks first', async () => {
  const { wrapper, calls } = await open(
    [eventTrack({ id: 1, status: 'ready' }), eventTrack({ id: 2, status: 'applied' })],
    { status: 'partially_applied' },
  )
  const [ready, applied] = wrapper.findAll('.v-rows .row .danger')
  await applied.trigger('click')
  await flushPromises()
  expect(calls.at(-1)).toMatchObject({ path: '/api/events/1/tracks/remove', body: { dry_run: true } })
  await ready.trigger('click')
  await flushPromises()
  expect(calls).toContainEqual({ method: 'DELETE', path: '/api/events/1/tracks/1', body: undefined })
})

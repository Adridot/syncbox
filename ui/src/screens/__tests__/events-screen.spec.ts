import { flushPromises } from '@vue/test-utils'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'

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
import { useDownloadsStore } from '../../stores/downloads'
import { usePlaceStore } from '../../stores/place'
import { useStatusStore } from '../../stores/status'
import EventsScreen from '../EventsScreen.vue'

const openedFolder = vi.hoisted(() => vi.fn())
vi.mock('../../shell', async (original) => ({
  ...(await original<typeof import('../../shell')>()),
  revealInFolder: openedFolder,
}))
beforeEach(() => {
  localStorage.clear()
  // A store left by an earlier test still retries the engine 800 ms later, and
  // its action makes its own Pinia the active one again: `useStatusStore()`
  // would then answer with that dead store. Held here, dropped after each test.
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
})
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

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
/** Opens a track the way a click does, and leaves its panel on screen. */
async function look(wrapper: Shown, title: string) {
  const row = wrapper.findAll('.v-rows .row').find((one) => one.text().includes(title))
  await row!.trigger('click')
  await flushPromises()
}
const titles = (wrapper: Shown) =>
  wrapper.findAll('.v-rows .row').map((row) => row.get('.title-line').text())
const notice = (wrapper: Shown) => wrapper.get('.notice').text()
const setStatus = (state: State, id: number, status: string) =>
  (state.tracks = state.tracks.map((track) => (track.id === id ? { ...track, status } : track)))

test('a discarded event cannot save its old view over a restored collection', async () => {
  const { wrapper } = await open([eventTrack()])
  const place = usePlaceStore()
  expect(place.events[1]).toBeDefined()
  place.views[2] = { filter: 'all', query: 'before', scroll: null }
  place.afterRestore()
  wrapper.unmount()
  expect(place.views).toEqual({})
})

test('each event says its day and how much it still waits for, the nearest first', async () => {
  stubEngine({
    'GET /api/events': {
      events: [
        event({ id: 1, name: 'Done', counts: { applied: 3, ignored: 1 } }),
        event({ id: 2, name: 'Empty' }),
        event({ id: 3, name: 'Left', counts: { applied: 1, removed_upstream: 2 } }),
        event({
          id: 4,
          name: 'Next',
          held_on: '2999-12-28',
          counts: { missing: 2, ambiguous: 1, ready: 4, removed_upstream: 1 },
        }),
      ],
    },
    'GET /api/events/4': { tracks: [] },
    'GET /api/events/4/link-imports': { imports: [] },
    'POST /api/events/4/claim': { claimed: [] },
  })
  const wrapper = await show(EventsScreen)
  const items = wrapper.findAll('.split-item')
  expect(items.map((item) => item.get('.state').text())).toEqual([
    '7 pending',
    '2 left the playlist',
    'No tracks yet',
    'All applied',
  ])
  // a day nobody gave is never made up
  expect(items.map((item) => item.get('.day').text())).toEqual([
    expect.stringContaining('28'),
    'No date',
    'No date',
    'No date',
  ])
  expect(wrapper.get('h1').text()).toBe('Next')
})

test('an event is applied with its exact figures, and only with Rekordbox closed', async () => {
  const { wrapper, calls } = await open([
    eventTrack({ id: 1, status: 'ready' }),
    eventTrack({ id: 2, status: 'matched' }),
    eventTrack({ id: 3, status: 'missing' }),
  ], {}, (state) => ({
    'POST /api/events/1/apply': () => {
      setStatus(state, 1, 'applied')
      setStatus(state, 2, 'applied')
      return { applied: 2 }
    },
  }))
  await press(wrapper, 'Review 2 tracks to send')
  const status = useStatusStore()
  status.recovery = { state: 'uncommitted', at: '2026-12-22 20:00:00' } as never
  status.rbOpen = true
  await flushPromises()
  // it can be read, not confirmed
  expect(button(wrapper, 'Quit Rekordbox to apply')!.attributes('disabled')).toBeDefined()
  status.rbOpen = false
  await flushPromises()
  expect(wrapper.get('.modal').text()).toContain('2 tracks get the tag of the event.')
  expect(wrapper.get('.modal').text()).toMatch(/Not sent this time:\s*1 to find · Title/)
  await wrapper.get('.modal .btn-play').trigger('click')
  await flushPromises()
  expect(calls.find((call) => call.path === '/api/events/1/apply')?.body.review).toEqual({
    name: 'Summer Set',
    default_tag: 'Summer Set',
    created_at: event().created_at,
    tracks: [
      { id: 1, status: 'ready', content_id: null, staging_file_path: null, review_identity: 'event-recording' },
      { id: 2, status: 'matched', content_id: null, staging_file_path: null, review_identity: 'event-recording' },
    ],
  })
  expect(notice(wrapper)).toBe('2 tracks are in Rekordbox, in the playlist “Summer Set”.')
  // “Rekordbox received nothing” was about the send before
  expect(status.read).toBe('2026-12-22 20:00:00')
})

test('an event already applied is applied again, not from scratch', async () => {
  const { wrapper, calls } = await open([eventTrack()], { status: 'partially_applied' }, () => ({
    'POST /api/events/1/reapply': { applied: 0 },
  }))
  await press(wrapper, 'Review 1 track to send')
  await wrapper.get('.modal .btn-play').trigger('click')
  await flushPromises()
  expect(calls.some((call) => call.path === '/api/events/1/reapply')).toBe(true)
  expect(notice(wrapper)).toContain('No tracks were applied.')
  expect(notice(wrapper)).toContain('Not applied: Title.')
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
  expect(button(wrapper, 'Review 1 track to send')).toBeDefined()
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
  expect(wrapper.get('.figures').text()).toBe('0 / 1 applied')

  await press(wrapper, '1 set aside')
  expect(titles(wrapper)).toEqual(['Refused'])
  await look(wrapper, 'Refused')
  await press(wrapper, 'Put back')
  // the filter is empty now: it goes away, and the whole list is back
  expect(button(wrapper, '1 set aside')).toBeUndefined()
  expect(titles(wrapper)).toEqual(['Kept', 'Refused'])
})

test('reading the playlist again says what changed, or that nothing did', async () => {
  const change = (track_id: number, kind: string, was: object | null = null) => ({ track_id, kind, was })
  let told: object = {
    changes: [
      change(2, 'added'), change(3, 'updated', { title: 'Old Name', artist: 'Artist' }),
      change(4, 'returned'), change(5, 'removed'),
    ],
    set_aside: 1,
  }
  const { wrapper } = await open(
    [
      eventTrack({ id: 1, title: 'Same' }),
      eventTrack({ id: 2, title: 'New One' }),
      eventTrack({ id: 3, title: 'New Name' }),
      eventTrack({ id: 4, title: 'Back Again' }),
      eventTrack({ id: 5, title: 'Gone', status: 'removed_upstream', prior_status: 'applied' }),
    ],
    {},
    (state) => ({
      'POST /api/events/1/refresh': () => told,
      'POST /api/events/1/tracks/5/keep': () => setStatus(state, 5, 'applied'),
    }),
  )
  await press(wrapper, 'Read the Spotify playlist again')
  expect(notice(wrapper)).toBe(
    'Playlist read again: 1 new, 1 updated, 1 back, 1 gone. 1 track you refused or removed stays out.')
  // in the list, each with what moved; the one that left is only a question
  expect(titles(wrapper)).toEqual(['New One', 'New Name', 'Back Again', 'Gone'])
  expect(wrapper.findAll('.row-note').map((one) => one.text())).toEqual([
    'Added to the playlist.', 'Before: Artist - Old Name', 'Back in the playlist.',
    'Left the playlist, still in Rekordbox. Your choice: keep it or remove it.',
  ])
  await look(wrapper, 'Gone')
  await press(wrapper, 'Keep')
  expect(wrapper.findAll('.row-note').at(-1)!.text()).toBe('Left the playlist, kept here.')
  await press(wrapper, 'All')
  expect(titles(wrapper)).toEqual(['Same', 'New One', 'New Name', 'Back Again', 'Gone'])

  // Spotify does not answer: the list stays where it was
  told = refuse(404, 'spotify_api_error', { status_code: 404 })
  await press(wrapper, 'Read the Spotify playlist again')
  expect(titles(wrapper)).toHaveLength(5)

  told = { changes: [], set_aside: 0 }
  await press(wrapper, 'Read the Spotify playlist again')
  expect(notice(wrapper)).toBe('The playlist has not changed.')
  expect(button(wrapper, '4 changes')).toBeUndefined()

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

  await press(wrapper, '3 left the playlist')
  expect(titles(wrapper)).toEqual(['Gone One', 'Gone Two', 'Gone Three'])
  await look(wrapper, 'Gone One')
  await press(wrapper, 'Keep')
  expect(titles(wrapper)).toEqual(['Gone Two', 'Gone Three'])

  await press(wrapper, 'Remove 2 tracks…')
  expect(calls.at(-1)!.body).toEqual({ track_ids: [3, 4], dry_run: true })
  await wrapper.get('.modal .btn-danger').trigger('click')
  await flushPromises()
  expect(notice(wrapper)).toBe('2 tracks removed from the event.')
  expect(wrapper.findAll('.meter .filter')).toHaveLength(1)
  expect(wrapper.get('.meter .filter').text()).toBe('2 / 2 applied')
  expect(titles(wrapper)).toEqual(['Still There', 'Gone One'])
  expect(wrapper.text()).not.toContain('Withdrawn')
})

test('a track never written to Rekordbox leaves at once; one that was asks first', async () => {
  const { wrapper, calls } = await open(
    [
      eventTrack({ id: 1, title: 'New', status: 'ready' }),
      eventTrack({ id: 2, title: 'Old', status: 'applied' }),
    ],
    { status: 'partially_applied' },
  )
  await look(wrapper, 'Old')
  await press(wrapper, 'Remove from the event')
  expect(calls.at(-1)).toMatchObject({ path: '/api/events/1/tracks/remove', body: { dry_run: true } })
  await look(wrapper, 'New')
  await press(wrapper, 'Remove from the event')
  expect(calls).toContainEqual({ method: 'DELETE', path: '/api/events/1/tracks/1', body: undefined })
})

test('tracks are ticked before the review, and stay ticked out of view', async () => {
  const { wrapper, calls } = await open(
    [
      eventTrack({ id: 1, title: 'One', status: 'applied' }),
      eventTrack({ id: 2, title: 'Two', status: 'applied' }),
      eventTrack({ id: 3, title: 'Three', status: 'ready' }),
      eventTrack({ id: 4, title: 'Refused', status: 'ignored' }),
    ],
    { status: 'partially_applied' },
    () => ({
      'POST /api/events/1/tracks/remove': {
        needs_rekordbox: true, tracks: [], entries: [], expected_file_deletions: [],
      },
    }),
  )
  await press(wrapper, 'Select tracks to remove…')
  expect(button(wrapper, 'Review the removal…')!.attributes('disabled')).toBeDefined()
  await wrapper.get('.row[data-id="1"]').trigger('click')
  await wrapper.get('.row[data-id="1"]').trigger('keydown', { key: 'ArrowDown' })
  await wrapper.get('.row[data-id="2"]').trigger('keydown', { key: ' ' })
  expect(wrapper.find('.side-panel').exists()).toBe(false) // it ticks, it does not open
  expect(wrapper.findAll('.row[aria-selected="true"]')).toHaveLength(2)

  await wrapper.get<HTMLInputElement>('input[type="search"]').setValue('two')
  expect(wrapper.get('.next [role="status"]').text()).toMatch(/2 tracks selected\s*1 of them out of view/)
  await press(wrapper, 'Review the removal…')
  expect(calls.at(-1)!.body).toEqual({ track_ids: [1, 2], dry_run: true })
  await press(wrapper, 'Remove 2 tracks')
  expect(wrapper.find('.tick').exists()).toBe(false)
  wrapper.unmount()
})

test('ticking what is shown takes nothing else, and leaves the keyboard in the list', async () => {
  const { wrapper } = await open(
    [
      eventTrack({ id: 1, title: 'One', status: 'applied' }),
      eventTrack({ id: 2, title: 'Two', status: 'applied' }),
      eventTrack({ id: 3, title: 'Two again', status: 'applied' }),
    ],
    { status: 'applied' },
  )
  document.body.append(wrapper.element)
  await press(wrapper, 'Select tracks to remove…')
  await wrapper.get<HTMLInputElement>('input[type="search"]').setValue('two')
  await press(wrapper, 'Select the 2 tracks shown')
  await flushPromises()
  expect(wrapper.get('.next [role="status"]').text()).toBe('2 tracks selected')
  // the button is gone: the keyboard is not lost with it
  expect(document.activeElement?.getAttribute('data-id')).toBe('2')
  wrapper.unmount()
})

test('an event whose deletion was cut can only be finished', async () => {
  const { wrapper, calls } = await open(
    [eventTrack({ status: 'applied' })], { delete_phase: 'committed' },
    () => ({ 'POST /api/events/1/delete': { resume: 'cleanup', tracks: [], expected_file_deletions: [] } }),
  )
  expect(wrapper.get('.split-item .state').text()).toBe('Deletion to finish')
  expect(wrapper.findAll('.row')).toHaveLength(0)
  for (const gone of ['Read the Spotify playlist again', 'Add files from a folder…', 'Pin to the top', 'Name and date…'])
    expect(button(wrapper, gone)).toBeUndefined()
  expect(calls.some((call) => /claim|match/.test(call.path))).toBe(false)
  await press(wrapper, 'Finish deleting…')
  expect(calls.at(-1)).toMatchObject({ path: '/api/events/1/delete' })
  expect(wrapper.get('.modal .btn-danger').text()).toBe('Finish the cleanup')
  wrapper.unmount()
})

test('files outside the list go to the trash from their panel', async () => {
  let files = [{ path: '/x/audio/a.wav', mark: 'm1' }]
  let permanently = false
  const { wrapper, calls } = await open([eventTrack({ status: 'applied' })], {}, () => ({
    'GET /api/events/1/unlisted': () => ({ unlisted: files }),
    'POST /api/events/1/unlisted/trash': () => ((files = []), { removed_files: ['/x/audio/a.wav'], permanently }),
  }))
  await press(wrapper, '1 file outside the list')
  await press(wrapper, 'Move 1 file to the trash')
  expect(calls.find((call) => call.path.endsWith('/trash'))!.body).toEqual({
    files: [{ path: '/x/audio/a.wav', mark: 'm1' }], // the engine checks that it is still the same
  })
  expect(notice(wrapper)).toBe('1 file moved to the trash.')
  expect(wrapper.find('.side-panel').exists()).toBe(false)

  files = [{ path: '/x/audio/a.wav', mark: 'm2' }]
  permanently = true // a disk without a trash
  window.dispatchEvent(new Event('focus'))
  await flushPromises()
  await press(wrapper, '1 file outside the list')
  await press(wrapper, 'Move 1 file to the trash')
  expect(notice(wrapper)).toBe('1 file deleted for good.')
  wrapper.unmount()
})

// --- finding one's place again ----------------------------------------------
/** Two nights on one engine; `show` can be called again, as a relaunch. */
function twoNights() {
  const nights = {
    events: [
      event({ id: 1, name: 'Maud & Léo', pinned: 1, held_on: '2999-12-28' }),
      event({ id: 2, name: 'Club Atlas', held_on: '2999-12-23' }),
    ],
    tracks: Array.from({ length: 41 }, (_, i) =>
      eventTrack({
        id: i + 1,
        spotify_track_id: `t${i + 1}`,
        title: i === 37 ? 'Vague à l’âme' : `Track ${i + 1}`,
        status: i === 9 ? 'ready' : 'applied',
      }),
    ),
  }
  stubEngine({
    'GET /api/events': () => ({ events: nights.events }),
    ...Object.fromEntries(
      [1, 2].flatMap((id) => [
        [`GET /api/events/${id}`, () => ({ tracks: id === 1 ? nights.tracks : [eventTrack({ id: 90 })] })],
        [`GET /api/events/${id}/link-imports`, { imports: [] }],
        [`POST /api/events/${id}/claim`, { claimed: [] }],
      ]),
    ),
  })
  return nights
}
const activeRow = (wrapper: Shown) => wrapper.find('.row[aria-selected="true"]')
const pick = async (wrapper: Shown, name: string) => {
  await wrapper.get(`.split-item[title="${name}"]`).trigger('click')
  await flushPromises()
}
const search = (wrapper: Shown) => wrapper.get<HTMLInputElement>('input[type="search"]')

test('another event and back: same track, same search; after a relaunch the whole set', async () => {
  twoNights()
  const wrapper = await show(EventsScreen)
  // nothing remembered yet: the first track that waits for something
  expect(activeRow(wrapper).attributes('data-id')).toBe('10')
  await search(wrapper).setValue('AME') // accents and case do not matter
  await look(wrapper, 'Vague')

  await pick(wrapper, 'Club Atlas')
  expect(wrapper.find('.side-panel').exists()).toBe(false)
  expect(search(wrapper).element.value).toBe('')
  await pick(wrapper, 'Maud & Léo')
  expect(search(wrapper).element.value).toBe('AME')
  expect(activeRow(wrapper).attributes('data-id')).toBe('38')
  wrapper.unmount()

  const relaunched = await show(EventsScreen)
  expect(relaunched.get('h1').text()).toBe('Maud & Léo')
  expect(search(relaunched).element.value).toBe('')
  expect(activeRow(relaunched).attributes('data-id')).toBe('38')
})

test('an event left right after a scroll comes back at the same place', async () => {
  twoNights()
  const wrapper = await show(EventsScreen)
  // the scroll event has not been fired yet
  wrapper.get('.table-body').element.scrollTop = 700
  await pick(wrapper, 'Club Atlas')
  await pick(wrapper, 'Maud & Léo')
  expect(wrapper.get('.table-body').element.scrollTop).toBe(700)
  wrapper.unmount()
})

test('slow leads never move the list under the user', async () => {
  const tracks = Array.from({ length: 41 }, (_, i) =>
    eventTrack({ id: i + 1, title: `Song ${i + 1}`, status: i % 2 ? 'missing' : 'applied' }),
  )
  let arrive = () => {}
  const { wrapper } = await open(tracks, {}, () => ({
    'GET /api/missing/event': async () => {
      await new Promise<void>((resolve) => { arrive = resolve })
      return { entries: tracks.map((track) => ({
        ...track, purchase_links: [], acquisition: { available: true, provider: 'deezer' },
      })) }
    },
  }))
  // the row to work on is known at once
  expect(activeRow(wrapper).attributes('data-id')).toBe('2')
  const list = wrapper.get('.table-body').element
  list.scrollTop = 900
  arrive()
  await flushPromises()
  expect(button(wrapper, 'Download 20 tracks')).toBeDefined()
  expect(list.scrollTop).toBe(900)
  wrapper.unmount()
})

test('what is gone is told, and nothing takes its place by itself', async () => {
  const nights = twoNights()
  const first = await show(EventsScreen)
  await search(first).setValue('38') // by its number in the set
  await look(first, 'Vague')
  first.unmount()

  // the engine gave the number of the track to another one
  nights.tracks[37] = eventTrack({ id: 38, spotify_track_id: 'other', title: 'Other' })
  const second = await show(EventsScreen)
  expect(notice(second)).toContain('“Vague à l’âme” is not in this set any more.')
  expect(activeRow(second).exists()).toBe(false)
  second.unmount()

  nights.events = [event({ id: 1, name: 'New one', created_at: '2026-12-22 10:00:00' }), nights.events[1]]
  const third = await show(EventsScreen)
  expect(notice(third)).toContain('“Maud & Léo” does not exist any more.')
  expect(third.find('h1').exists()).toBe(false)
  third.unmount()
  // told once
  const fourth = await show(EventsScreen)
  expect(fourth.find('.notice').exists()).toBe(false)
  expect(fourth.get('h1').text()).toBe('Club Atlas')
})

test('reusing an event ID during a refresh cannot retarget an open panel', async () => {
  const nights = twoNights()
  const wrapper = await show(EventsScreen)
  await look(wrapper, 'Track 10')
  nights.events[0] = event({ id: 1, name: 'New set', created_at: '2026-12-22 10:00:00' })
  useDownloadsStore().finished++
  await flushPromises()
  expect(notice(wrapper)).toContain('“Maud & Léo” does not exist any more.')
  expect(wrapper.find('.side-panel').exists()).toBe(false)
  expect(wrapper.find('h1').exists()).toBe(false)
  wrapper.unmount()
})

test('the keyboard: ⌘F, one Tab, arrows, Return, and Escape one step at a time', async () => {
  twoNights()
  const wrapper = await show(EventsScreen)
  document.body.appendChild(wrapper.element)
  const focused = () => document.activeElement?.getAttribute('data-id')
  window.dispatchEvent(new KeyboardEvent('keydown', { key: 'f', metaKey: true }))
  expect(document.activeElement).toBe(search(wrapper).element)
  // Tab stops on one row of the list, the active one
  expect(wrapper.findAll('.row[tabindex="0"]').map((row) => row.attributes('data-id'))).toEqual(['10'])

  const type = async (key: string) => {
    document.activeElement!.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true }))
    await flushPromises()
  }
  await search(wrapper).setValue('track 1')
  await type('ArrowDown')
  expect(focused()).toBe('10')
  await type('ArrowDown')
  expect(focused()).toBe('11')
  await type('Enter')
  expect(document.activeElement).toBe(wrapper.get('.side-panel').element)
  await type('Escape')
  expect(wrapper.find('.side-panel').exists()).toBe(false)
  expect(focused()).toBe('11')
  expect(search(wrapper).element.value).toBe('track 1')
  await type('Escape')
  expect(search(wrapper).element.value).toBe('')
  expect(focused()).toBe('11')
  wrapper.unmount()
})

test('the button says what it takes, even out of view, and never follows the filter', async () => {
  const { wrapper } = await open([
    eventTrack({ id: 1, title: 'Falaise', status: 'ready' }),
    eventTrack({ id: 2, title: 'Mirage', status: 'ready' }),
  ])
  await search(wrapper).setValue('mirage')
  expect(titles(wrapper)).toEqual(['Mirage'])
  expect(wrapper.get('footer.next').text()).toContain('1 out of view')
  expect(button(wrapper, 'Review 2 tracks to send')).toBeDefined()
  await press(wrapper, 'Review 2 tracks to send')
  expect(wrapper.get('.modal').text()).toContain('1 out of view')
  expect(wrapper.get('.modal').text()).toContain('My Tag · Situation / Summer Set')
  expect(wrapper.get('.modal').text()).toContain('0 → 2 of 2 applied')
  expect(wrapper.findAll('.modal li').map((one) => one.text())).toEqual([
    expect.stringContaining('Falaise'), expect.stringContaining('Mirage'),
  ])
  wrapper.unmount()
})

test('every track the button counts is out of view, not only the one it opens', async () => {
  const { wrapper } = await open([
    ...['Falaise', 'Ondes', 'Verre'].map((title, i) => eventTrack({ id: i + 1, title, status: 'missing' })),
    eventTrack({ id: 4, title: 'Mirage', status: 'applied' }),
  ])
  await search(wrapper).setValue('mirage')
  expect(button(wrapper, 'Find 3 missing tracks')).toBeDefined()
  expect(wrapper.get('footer.next').text()).toContain('3 out of view')
  wrapper.unmount()
})

test('a version is chosen by the user alone, for this event', async () => {
  const candidate = (content_id: string, title: string, confidence: number) => ({
    content_id, title, artist: 'Nora Venn', duration_ms: 268000, bit_rate: 320, confidence,
  })
  const { wrapper, calls } = await open(
    [eventTrack({ status: 'ambiguous', title: 'Mirage', content_id: 'radio' })],
    {},
    (state) => ({
      'GET /api/events/1/tracks/1/candidates': {
        candidates: [candidate('radio', 'Mirage (Radio Edit)', 90), candidate('club', 'Mirage (Club Mix)', 88)],
      },
      'POST /api/events/1/tracks/1/match': () => setStatus(state, 1, 'matched'),
    }),
  )
  await press(wrapper, 'Pick a version for 1 track')
  const radios = wrapper.findAll<HTMLInputElement>('.side-panel [type="radio"]')
  // the engine's best guess is not a choice
  expect(radios.map(({ element }) => element.checked)).toEqual([false, false])
  expect(button(wrapper, 'Use it in')).toBeUndefined()
  await radios[1].setValue(true)
  await press(wrapper, 'Use it in Summer Set')
  expect(calls).toContainEqual({
    method: 'POST', path: '/api/events/1/tracks/1/match', body: { content_id: 'club' },
  })
  expect(wrapper.find('.side-panel').exists()).toBe(false)
  expect(button(wrapper, 'Review 1 track to send')).toBeDefined()
})

test('namesakes show their file and, only when needed, their folder or entry ID', async () => {
  vi.stubGlobal('__TAURI_INTERNALS__', {})
  const candidate = (content_id: string, file_path: string) => ({
    content_id, file_path, title: 'Mirage', artist: 'Nora Venn', duration_ms: 268000,
    format: 'WAV', analysed: null, same_title_artist: true, confidence: 99,
  })
  const { wrapper, calls } = await open([eventTrack({ status: 'ambiguous', title: 'Mirage' })], {}, () => ({
    'GET /api/events/1/tracks/1/candidates': { candidates: [
      candidate('1', '/Live/Edit.wav'),
      candidate('2', '/Studio/Edit.wav'),
      candidate('3', '/Live/Radio.wav'),
      candidate('4', '/Studio/Edit.wav'),
    ] },
  }))
  await press(wrapper, 'Pick a version for 1 track')
  const files = wrapper.findAll('.version .file').map((file) => file.text().replace(/\s+/g, ''))
  expect(files).toEqual(['/Live/Edit.wav', '/Studio/Edit.wav#2', 'Radio.wav', '/Studio/Edit.wav#4'])
  expect(wrapper.get('.version').text()).toContain('Analysis unknown')
  expect(wrapper.findAll('.version .listen')).toHaveLength(4)
  await wrapper.findAll('.version .btn-icon')[1].trigger('click')
  expect(openedFolder).toHaveBeenLastCalledWith('/Studio/Edit.wav')
  expect(wrapper.find('.version input:checked').exists()).toBe(false)
  expect(calls.some(({ path }) => path.endsWith('/tracks/1/match'))).toBe(false)
  wrapper.unmount()
})

test('a delayed choice updates its row without closing the next track', async () => {
  let finish!: () => void
  const saved = new Promise<void>((resolve) => { finish = resolve })
  const { wrapper } = await open([
    eventTrack({ id: 1, title: 'Mirage', status: 'ambiguous' }),
    eventTrack({ id: 2, title: 'Nocturne', status: 'applied' }),
  ], {}, (state) => ({
    'GET /api/events/1/tracks/1/candidates': {
      candidates: [{ content_id: 'long', title: 'Extended', artist: null, confidence: 99 }],
    },
    'POST /api/events/1/tracks/1/match': async () => {
      await saved
      setStatus(state, 1, 'matched')
      return {}
    },
  }))
  await press(wrapper, 'Pick a version for 1 track')
  await wrapper.get('.side-panel input').setValue(true)
  await press(wrapper, 'Use it in Summer Set')
  await look(wrapper, 'Nocturne')
  finish()
  await flushPromises()
  expect(wrapper.get('.side-panel h2').text()).toBe('Nocturne')
  expect(button(wrapper, 'Review 1 track to send')).toBeDefined()
  wrapper.unmount()
})

test('an event is created in one dialog; a name already taken is explained there', async () => {
  let taken = true
  const { wrapper, calls } = await open([], {}, (state) => ({
    'POST /api/events': (body: object) => {
      if (taken) return refuse(400, 'event_name_taken')
      state.event = event({ id: 1, ...body })
      return state.event
    },
  }))
  await wrapper.get('button[aria-label="New event"]').trigger('click')
  await wrapper.get('#event-name').setValue('Club Atlas')
  await wrapper.get('#event-day').setValue('2999-12-23')
  await wrapper.get('#new-event').trigger('submit')
  await flushPromises()
  expect(wrapper.get('.modal [role="alert"]').text()).toContain('already has this name')
  expect(wrapper.get<HTMLInputElement>('#event-name').element.value).toBe('Club Atlas')

  taken = false
  await wrapper.get('#new-event').trigger('submit')
  await flushPromises()
  expect(calls.filter((call) => call.path === '/api/events' && call.method === 'POST').at(-1)!.body).toEqual({
    name: 'Club Atlas', held_on: '2999-12-23', manual: true,
  })
  expect(wrapper.find('.modal').exists()).toBe(false)
  expect(wrapper.get('h1').text()).toBe('Club Atlas')
})

test('once in Rekordbox, an event keeps its name; its day still changes', async () => {
  const { wrapper, calls } = await open([eventTrack({ status: 'applied' })], { status: 'applied' })
  await press(wrapper, 'Name and date…')
  expect(wrapper.get('#event-name').attributes('readonly')).toBeDefined()
  await wrapper.get('#event-day').setValue('2999-12-31')
  await wrapper.get('#new-event').trigger('submit')
  await flushPromises()
  expect(calls).toContainEqual({ method: 'PATCH', path: '/api/events/1', body: { held_on: '2999-12-31' } })
})

test('what is ready can be sent while the rest downloads, from the menu and the track panel', async () => {
  const { wrapper } = await open([
    eventTrack({ id: 1, title: 'Riviera', status: 'ready' }),
    eventTrack({ id: 2, title: 'Ondes', status: 'missing' }),
  ])
  const { states } = useDownloadsStore()
  states['event:2'] = { phase: 'running' }
  await flushPromises()
  await look(wrapper, 'Riviera')
  expect(wrapper.get('.side-panel .btn-primary').text()).toBe('Review 1 track to send')
  const item = wrapper.findAll('[role="menuitem"]').find((one) => one.text() === 'Review 1 track to send')!
  await item.trigger('click')
  await flushPromises()
  expect(wrapper.get('.modal').text()).toContain('Riviera')
  wrapper.unmount()
})

test.each(['long', 'radio'])('a replacement during review blocks confirmation with content ID %s', async (id) => {
  const { wrapper, state, calls } = await open([eventTrack({
    title: 'Mirage', status: 'matched', content_id: 'long',
    matched_version: { artist: 'Nora Venn', title: 'Mirage (Extended Mix)', duration_ms: 375000 },
  })])
  await press(wrapper, 'Review 1 track to send')
  expect(wrapper.get('.modal li').text()).toContain('Mirage (Extended Mix)')
  expect(wrapper.get('.modal li').text()).toContain('6:15')
  state.tracks = [eventTrack({
    title: 'Mirage', status: 'matched', content_id: id,
    review_identity: id === 'long' ? 'replacement' : 'event-recording',
  })]
  useDownloadsStore().finished++
  await flushPromises()
  expect(wrapper.find('.modal .btn-play').exists()).toBe(false)
  expect(wrapper.get('.modal [role="alert"]').text()).toContain('Nothing was written')
  expect(wrapper.get('.modal li').text()).toContain('Another version or file')
  await press(wrapper, 'Review the new plan')
  expect(wrapper.get('.modal .btn-play').attributes('disabled')).toBeUndefined()
  expect(calls.some((call) => call.path.endsWith('/apply'))).toBe(false)
  wrapper.unmount()
})

test('the reference case: a filter hides two of three, then Ondes is lost between review and confirmation', async () => {
  let refused = false
  const { wrapper, calls } = await open([
    ...Array.from({ length: 40 }, (_, i) => eventTrack({ id: i + 1, title: `Song ${i + 1}`, status: 'applied' })),
    eventTrack({ id: 41, title: 'Mirage', status: 'matched' }),
    eventTrack({ id: 42, title: 'Riviera', status: 'ready' }),
    eventTrack({ id: 43, title: 'Ondes', status: 'ready' }),
  ], { name: 'Maud & Léo', default_tag: 'Maud & Léo', status: 'partially_applied' }, (state) => ({
    'POST /api/events/1/reapply': () => {
      if (refused) {
        setStatus(state, 41, 'applied')
        setStatus(state, 42, 'applied')
        return { applied: 2 }
      }
      refused = true
      setStatus(state, 43, 'missing') // its file is gone
      return refuse(409, 'stale_snapshot')
    },
  }))
  await wrapper.get('input[type="search"]').setValue('Mirage')
  await press(wrapper, 'Review 3 tracks to send')
  const modal = () => wrapper.get('.modal')
  expect(modal().text()).toContain('Situation / Maud & Léo')
  expect(modal().text()).toContain('2 out of view')
  expect(modal().text()).toContain('40 → 43 of 43')
  const confirm = modal().get('.btn-play')
  void confirm.trigger('click') // twice in a row: one request
  await confirm.trigger('click')
  await flushPromises()
  const sent = () => calls.filter((call) => call.path.endsWith('/reapply'))
  expect(sent()).toHaveLength(1)
  expect(modal().find('.btn-play').exists()).toBe(false)
  expect(modal().findAll('li').map((li) => li.text())).toEqual([expect.stringMatching(/Ondes.*To find/)])
  await press(wrapper, 'Review the new plan')
  expect(modal().text()).toContain('40 → 42 of 43')
  expect(modal().text()).toContain('1 to find · Ondes')
  expect(sent()).toHaveLength(1) // a new plan needs a new agreement
  await modal().get('.btn-play').trigger('click')
  await flushPromises()
  expect(sent()[1].body.review.tracks.map((track: { id: number }) => track.id)).toEqual([41, 42])
  expect(notice(wrapper)).toContain('2 tracks are in Rekordbox')
  wrapper.unmount()
})

test('a download that ends during the review waits for the next one', async () => {
  const { wrapper, calls, state } = await open(
    [eventTrack({ id: 1, title: 'Mirage', status: 'matched' }), eventTrack({ id: 2, title: 'Ondes', status: 'missing' })], {},
    (now) => ({
      'POST /api/events/1/apply': () => {
        setStatus(now, 1, 'applied')
        return { applied: 1 }
      },
    }),
  )
  await press(wrapper, 'Review 1 track to send')
  setStatus(state, 2, 'ready')
  useDownloadsStore().finished++
  await flushPromises()
  await wrapper.get('.modal .btn-play').trigger('click')
  await flushPromises()
  const [sent] = calls.filter((call) => call.path.endsWith('/apply'))
  expect(sent.body.review.tracks.map((track: { id: number }) => track.id)).toEqual([1])
  wrapper.unmount()
})

test('the engine stops while sending: nothing is claimed, and nothing leaves twice', async () => {
  let down = false
  const { wrapper, calls } = await open([eventTrack({ title: 'Ondes' })], {}, (state) => {
    const alive = (answer: () => unknown) => () => {
      if (down) throw new TypeError('connection refused')
      return answer()
    }
    return {
      'GET /api/events': alive(() => ({ events: [state.event] })),
      'GET /api/events/1': alive(() => ({ ...state.event, tracks: state.tracks })),
      'POST /api/events/1/apply': () => {
        setStatus(state, 1, 'applied') // written, then settled when the engine came back
        down = true
        throw new TypeError('connection reset')
      },
    }
  })
  await press(wrapper, 'Review 1 track to send')
  await wrapper.get('.modal .btn-play').trigger('click')
  await flushPromises()
  expect(wrapper.get('.modal [role="alert"]').text()).toContain('The outcome is unknown')
  expect(wrapper.get('.modal').text()).not.toContain('Nothing was written')
  // still down: the event stays on screen, the old rows make no new plan, and it says so
  await press(wrapper, 'Check now')
  expect(wrapper.get('.modal [role="alert"]').text()).toContain('The outcome is unknown')
  expect(wrapper.get('.modal .field-error').text()).toContain('could not be read again')
  expect(wrapper.find('.modal .btn-play').exists()).toBe(false)
  down = false
  await press(wrapper, 'Check now')
  expect(wrapper.find('.modal').exists()).toBe(false)
  expect(notice(wrapper)).toContain('1 track is in Rekordbox')
  expect(calls.filter((call) => call.path.endsWith('/apply'))).toHaveLength(1)
  wrapper.unmount()
})

test('once the engine is back, the send says by itself how it ended', async () => {
  for (const ended of ['unsent', 'repaired', 'pending'] as const) {
    let down = false
    const { wrapper } = await open([eventTrack({ title: 'Ondes' })], {}, () => ({
      'GET /api/status': () => {
        if (down) throw new TypeError('connection refused')
        return ended === 'unsent' ? {} : {
          link_recovery_pending: ended === 'pending',
          link_recovery: interrupted({ state: ended === 'pending' ? 'blocked' : ended }),
        }
      },
      'POST /api/events/1/apply': () => {
        down = true
        throw new TypeError('connection reset')
      },
    }))
    await press(wrapper, 'Review 1 track to send')
    await wrapper.get('.modal .btn-play').trigger('click')
    await flushPromises()
    expect(wrapper.get('.modal [role="alert"]').text(), ended).toContain('The outcome is unknown')
    down = false
    await useStatusStore().refresh() // the poll
    await flushPromises()
    if (ended === 'unsent') {
      expect(wrapper.get('.modal [role="alert"]').text()).toContain('Nothing was written')
      await press(wrapper, 'Review the new plan')
      expect(wrapper.find('.modal .btn-play').exists()).toBe(true)
    } else {
      expect(wrapper.find('.modal').exists(), ended).toBe(false)
      expect(useStatusStore().diagnosing, ended).toBe(true)
    }
    wrapper.unmount()
  }
})

test('a new plan that cannot be read says so', async () => {
  let refused = false
  const { wrapper } = await open([eventTrack()], {}, (state) => ({
    'GET /api/events/1': () => (refused ? refuse(500, 'internal_error') : { ...state.event, tracks: state.tracks }),
    'POST /api/events/1/apply': () => {
      refused = true
      return refuse(409, 'stale_snapshot')
    },
  }))
  await press(wrapper, 'Review 1 track to send')
  await wrapper.get('.modal .btn-play').trigger('click')
  await flushPromises()
  await press(wrapper, 'Review the new plan')
  expect(wrapper.get('.modal .field-error').text()).toContain('could not be read again')
  expect(wrapper.find('.modal .btn-play').exists()).toBe(false)
  wrapper.unmount()
})

test('without its drive an event is not sent, and one track left out is named', async () => {
  let answer: () => object = () => refuse(409, 'conflict', { message: 'storage_unavailable' })
  const { wrapper } = await open(
    [eventTrack({ id: 1, title: 'Mirage' }), eventTrack({ id: 2, title: 'Ondes' })], {},
    (state) => ({
      'POST /api/events/1/apply': () => {
        const now = answer()
        if (!(now instanceof Response)) setStatus(state, 1, 'applied')
        return now
      },
    }))
  await press(wrapper, 'Review 2 tracks to send')
  await wrapper.get('.modal .btn-play').trigger('click')
  await flushPromises()
  expect(wrapper.get('.modal .field-error').text()).toContain('Nothing was written. The music folder')
  answer = () => ({ applied: 1 })
  await wrapper.get('.modal .btn-play').trigger('click')
  await flushPromises()
  expect(notice(wrapper)).toContain('1 track is in Rekordbox')
  expect(notice(wrapper)).toContain('Not applied: Ondes.')
  wrapper.unmount()
})

const interrupted = (over: object = {}) => ({
  state: 'blocked', reason: 'audio_unavailable', kind: 'event', at: '2026-12-22 20:00:00',
  event_id: 1, name: 'Summer Set', tracks: 1, track_ids: [1], titles: ['Ondes'], ...over,
})

test('a write cut short is checked at once, and its tracks are told apart until it is proven', async () => {
  let pending = false
  const { wrapper, calls } = await open(
    [eventTrack({ id: 1, title: 'Ondes' }), eventTrack({ id: 2, title: 'Riviera' })], {}, () => ({
      'POST /api/events/1/apply': () => {
        pending = true
        return refuse(409, 'link_recovery_required')
      },
      'POST /api/doctor/links/recover': { status: 'blocked' },
      'GET /api/status': () => (pending
        ? { rb_open: false, link_recovery_pending: true, link_recovery: interrupted() }
        : { rb_open: false }),
    }))
  await press(wrapper, 'Review 2 tracks to send')
  await wrapper.get('.modal .btn-play').trigger('click')
  await flushPromises()
  expect(calls.some((call) => call.path === '/api/doctor/links/recover')).toBe(true)
  expect(wrapper.find('.modal').exists()).toBe(false)
  expect(useStatusStore().diagnosing).toBe(true)
  const states = wrapper.findAll('.v-rows .row .status').map((one) => one.text())
  expect(states).toEqual(['To check', 'Ready to apply'])
  expect(wrapper.find('footer.next').exists()).toBe(false)

  // proven later: the list is read again by itself
  pending = false
  const before = calls.filter((call) => call.path === '/api/events/1').length
  await useStatusStore().refresh()
  await flushPromises()
  expect(calls.filter((call) => call.path === '/api/events/1').length).toBeGreaterThan(before)
  wrapper.unmount()
})

test('the other events are searched once, after the one on screen, as soon as it is possible', async () => {
  const obstacles = [{}, { unavailablePaths: ['storage_root'] }, { rbOpen: true }]
  for (const obstacle of obstacles) {
    const others = [
      event({ id: 1, name: 'Open', pinned: 1 }),
      event({ id: 2, name: 'Waiting', counts: { missing: 2 } }),
      event({ id: 3, name: 'Done', counts: { applied: 2 } }),
    ]
    const calls = stubEngine({
      'GET /api/events': { events: others },
      'GET /api/events/1': { tracks: [eventTrack({ status: 'missing' })] },
      'POST /api/events/1/match': { tracks: [eventTrack({ status: 'missing' })] },
      'POST /api/events/1/claim': { claimed: [] },
      'GET /api/events/1/link-imports': { imports: [] },
      'GET /api/missing/event': { entries: [] },
    })
    const wrapper = await show(EventsScreen, {}, () => {
      useStatusStore().$patch(obstacle as object)
    })
    const matched = () => calls.filter((call) => call.path.endsWith('/match')).map((call) => call.path)
    const all = ['/api/events/1/match', '/api/events/2/match']
    expect(matched()).toEqual('rbOpen' in obstacle || 'unavailablePaths' in obstacle ? [] : all)
    // the drive is back, Rekordbox quits
    useStatusStore().$patch((state) => Object.assign(state, { rbOpen: false, unavailablePaths: [] }))
    await flushPromises()
    expect(matched()).toEqual(all)
    // the others once only, the one on screen each time
    useStatusStore().rbOpen = true
    await flushPromises()
    useStatusStore().rbOpen = false
    await flushPromises()
    expect(matched()).toEqual([...all, '/api/events/1/match'])
    wrapper.unmount()
  }
})

test('a version comparison preserves source and removal actions even without candidates', async () => {
  const root = '/api/events/1/tracks/1'
  const { wrapper, calls } = await open([
    eventTrack({ status: 'ambiguous', title: 'Mirage', source_url: 'https://example.com/song' }),
  ], {}, () => ({
    [`GET ${root}/candidates`]: { candidates: [] },
  }))
  await press(wrapper, 'Pick a version for 1 track')
  expect(button(wrapper, 'Open the link')).toBeDefined()
  expect(button(wrapper, 'Remove from the event')).toBeDefined()
  await press(wrapper, 'Mark as missing')
  expect(calls).toContainEqual({ method: 'POST', path: `${root}/match`, body: { content_id: null } })
  wrapper.unmount()
})

test('an ambiguous track can be removed from its version panel', async () => {
  const { wrapper, calls } = await open([eventTrack({ status: 'ambiguous', title: 'Mirage' })], {}, (state) => ({
    'GET /api/events/1/tracks/1/candidates': { candidates: [] },
    'DELETE /api/events/1/tracks/1': () => (state.tracks = []),
  }))
  await press(wrapper, 'Pick a version for 1 track')
  await press(wrapper, 'Remove from the event')
  expect(calls).toContainEqual({ method: 'DELETE', path: '/api/events/1/tracks/1', body: undefined })
  expect(wrapper.find('.side-panel').exists()).toBe(false)
  wrapper.unmount()
})

test('after a choice the keyboard is back on the row, even if the busy button lost it', async () => {
  const { wrapper } = await open([eventTrack({ status: 'ambiguous', title: 'Mirage' })], {}, (state) => ({
    'GET /api/events/1/tracks/1/candidates': {
      candidates: [{ content_id: 'long', title: 'Extended', artist: null, confidence: 99 }],
    },
    'POST /api/events/1/tracks/1/match': () => {
      // what a browser does to a focused button that gets disabled
      ;(document.activeElement as HTMLElement).blur()
      return setStatus(state, 1, 'matched')
    },
  }))
  document.body.appendChild(wrapper.element)
  await press(wrapper, 'Pick a version for 1 track')
  await wrapper.get('.side-panel input').setValue(true)
  button(wrapper, 'Use it in Summer Set')!.element.focus()
  await press(wrapper, 'Use it in Summer Set')
  expect(document.activeElement?.getAttribute('data-id')).toBe('1')
  wrapper.unmount()
})

test('an alternate cut is visible, the other request is read-only and no cut is preselected', async () => {
  const { wrapper, calls } = await open([eventTrack({ status: 'ambiguous', title: 'Mirage' })], {}, () => ({
    'GET /api/events/1/tracks/1/candidates': {
      candidates: [
        { content_id: 'radio', title: 'Radio Edit', artist: null, confidence: 99 },
        { content_id: 'long', title: 'Extended Mix', artist: null, confidence: 0, same_title_artist: true },
        { content_id: 'other', title: 'Unrelated', artist: null, confidence: 25 },
      ],
      other_requests: [{ name: 'Club Atlas', position: 2 }],
    },
  }))
  await press(wrapper, 'Pick a version for 1 track')
  expect(wrapper.get('.side-panel details .choice').text()).toContain('Unrelated')
  expect(wrapper.findAll('.side-panel .choices > div .choice')).toHaveLength(2)
  expect(wrapper.get('.scope').text()).toContain('Club Atlas #2')
  expect(wrapper.find('.side-panel input:checked').exists()).toBe(false)
  useStatusStore().recoveryPending = true
  await flushPromises()
  expect(button(wrapper, 'Mark as missing')!.attributes('disabled')).toBeDefined()
  expect(wrapper.find('.add form').exists()).toBe(false)
  expect(search(wrapper).element.disabled).toBe(false)
  await wrapper.get('.switch').trigger('click')
  await wrapper.get('.side-panel [aria-current="true"]').trigger('click')
  expect(wrapper.find('.side-panel').exists()).toBe(false)
  expect(calls.some((call) => call.path.endsWith('/tracks/1/match'))).toBe(false)
  wrapper.unmount()
})

test('a set containing only tracks set aside has a way back', async () => {
  const { wrapper } = await open([eventTrack({ status: 'ignored', title: 'Hidden' })])
  expect(wrapper.get('.split-item .state').text()).toBe('1 set aside')
  expect(wrapper.text()).not.toContain('No matches')
  await wrapper.get('.none button').trigger('click')
  await look(wrapper, 'Hidden')
  expect(button(wrapper, 'Put back')).toBeDefined()
  expect(button(wrapper, 'Remove from the event')).toBeUndefined()
  wrapper.unmount()
})

test('a track download panel keeps the separate batch action reachable', async () => {
  const tracks = [1, 2].map((id) => eventTrack({ id, title: `Song ${id}`, status: 'missing' }))
  const { wrapper } = await open(tracks, {}, () => ({
    'GET /api/missing/event': { entries: tracks.map((track) => ({
      ...track, purchase_links: [], acquisition: { available: true, provider: 'deezer' },
    })) },
  }))
  await look(wrapper, 'Song 1')
  expect(wrapper.get('.side-panel .btn-primary').text()).toBe('Download')
  expect(wrapper.get('footer.next button').text()).toContain('Download 2 tracks via Deezer')
  expect(wrapper.findAll('.btn-primary')).toHaveLength(1)
  wrapper.unmount()
})

test('two downloads, one fails: it alone starts again, and the version ticked meanwhile is still there', async () => {
  const lead = (id: number) => ({ id, purchase_links: [], acquisition: { available: true, provider: 'deezer' } })
  const job = (id: number, track: number, status: string, more = {}) => ({
    id, scope: 'event', ref: String(track), event_id: 1, event_track_id: track, status, ...more,
  })
  let jobs: Array<ReturnType<typeof job>> = []
  const { wrapper, calls, state } = await open([
    eventTrack({ id: 1, title: 'Riviera', status: 'missing' }),
    eventTrack({ id: 2, title: 'Ondes', status: 'missing' }),
    eventTrack({ id: 3, title: 'Mirage', status: 'ambiguous' }),
  ], {}, (state) => ({
    'GET /api/missing/event': { entries: [lead(1), lead(2)] },
    'POST /api/acquisition/jobs/batch': ({ items }) => ({
      jobs: jobs.filter((one) => one.id !== 2 || items.length > 1)
        .filter((one) => items.some((item: { row_id: number }) => item.row_id === one.event_track_id)),
    }),
    'GET /api/acquisition/jobs': () => ({
      active: jobs.filter((one) => ['queued', 'running'].includes(one.status)),
      recent: [
        ...jobs.filter((one) => !['queued', 'running'].includes(one.status)),
        { ...job(9, 90, 'failed'), event_id: 2, event_name: 'Club Atlas', title: 'Sillage', owner_status: 'missing' },
        { ...job(8, 91, 'failed'), event_id: 2, event_name: 'Club Atlas', title: 'Settled', owner_status: 'applied' },
      ],
    }),
    'GET /api/events/1/tracks/3/candidates': {
      candidates: [
        { content_id: 'radio', title: 'Radio Edit', artist: null, confidence: 99, format: 'MP3', analysed: true },
        { content_id: 'long', title: 'Extended Mix', artist: null, confidence: 98, analysed: null },
      ],
    },
    'POST /api/events/1/tracks/3/match': () => setStatus(state, 3, 'matched'),
  }))
  const panel = () => wrapper.get('.side-panel')
  jobs = [job(1, 1, 'running'), job(2, 2, 'queued')]
  await press(wrapper, 'Download 2 tracks via Deezer')
  expect(panel().get('h2').text()).toBe('0 of 2 downloaded')
  // the other event is told apart, and what was settled there is not told at all
  const others = panel().get<HTMLDetailsElement>('details')
  expect(others.text()).toBe('1 other download')
  others.element.open = true
  await others.trigger('toggle')
  expect(others.text()).toContain('SillageClub Atlas')
  expect(others.text()).not.toContain('Settled')

  // the choice goes on while the files come in
  await press(wrapper, 'Pick a version for 1 track')
  expect(panel().text()).toContain('MP3')
  expect(panel().text()).toContain('Analysis unknown')
  await panel().findAll('[type="radio"]')[1].setValue(true)
  jobs = [job(1, 1, 'downloaded', { quality: 1 }), job(2, 2, 'failed', { error: 'provider_timeout' })]
  setStatus(state, 1, 'ready')
  setStatus(state, 2, 'acquisition_failed')
  await vi.waitFor(() => expect(button(wrapper, 'Retry Ondes')).toBeDefined(), 2000)

  await press(wrapper, 'Downloads')
  expect(panel().get('h2').text()).toBe('1 of 2 downloaded')
  expect(wrapper.findAll('.btn-primary')).toHaveLength(1)
  // the engine still tells the attempt that failed
  jobs = [
    job(3, 2, 'downloaded', { quality: 1 }), job(1, 1, 'downloaded', { quality: 1 }),
    job(2, 2, 'failed', { error: 'provider_timeout' }),
  ]
  setStatus(state, 2, 'ready')
  await panel().get('.btn-primary').trigger('click')
  await flushPromises()
  const asked = calls.filter((call) => call.path.endsWith('/jobs/batch')).map((call) => call.body.items)
  expect(asked.map((items) => items.map((item: { row_id: number }) => item.row_id))).toEqual([[1, 2], [2]])
  expect(panel().get('h2').text()).toBe('2 of 2 downloaded')

  await press(wrapper, 'Back to the comparison')
  expect(panel().findAll<HTMLInputElement>('[type="radio"]').map(({ element }) => element.checked)).toEqual([false, true])
  await press(wrapper, 'Use it in Summer Set')
  expect(calls).toContainEqual({ method: 'POST', path: '/api/events/1/tracks/3/match', body: { content_id: 'long' } })
  wrapper.unmount()
})

test('a track says file, analysis and tag apart, and what is not known stays unknown', async () => {
  let facts: object = { file: true, entry: true, analysed: null, tagged: false, version: null }
  const { wrapper } = await open([
    eventTrack({ status: 'applied', title: 'Falaise', content_id: '7', source_provider: 'deezer', cover_url: 'https://cdn-images.dzcdn.net/a.jpg' }),
  ], {}, () => ({ 'GET /api/events/1/tracks/1/facts': () => facts }))
  await look(wrapper, 'Falaise')
  const said = () => wrapper.findAll('.side-panel dd').map((one) => one.text())
  expect(said()).toEqual(expect.arrayContaining([
    'Exact link, Deezer', 'Present', 'Unknown', 'Analysis unknown', 'The tag is no longer there',
  ]))
  // artwork that does not load gives way to the drawing
  const art = wrapper.get('.side-panel img.sleeve')
  expect(art.attributes('src')).toContain('dzcdn.net')
  await art.trigger('error')
  expect(wrapper.find('.side-panel svg.sleeve').exists()).toBe(true)

  // deleted in Rekordbox: said once, and nothing is said of its tag
  facts = { file: null, entry: false, analysed: null, tagged: null, version: null }
  await wrapper.get('[aria-label="Close the panel"]').trigger('click')
  await look(wrapper, 'Falaise')
  expect(said()).toContain('No longer in Rekordbox')
  expect(said()).not.toContain('Analysis unknown')
  // the engine does not answer: nothing is claimed
  facts = refuse(503, 'engine_busy')
  await wrapper.get('[aria-label="Close the panel"]').trigger('click')
  await look(wrapper, 'Falaise')
  expect(said()).toEqual(expect.arrayContaining(['Not checked', 'Unknown', 'Analysis unknown']))
  wrapper.unmount()
})

test('“mark as missing” can be undone, and a download turned off says where to turn it on', async () => {
  const { wrapper } = await open([
    eventTrack({ status: 'missing', title: 'Mirage', chosen_content_id: '' }),
  ], {}, () => ({
    'GET /api/missing/event': { entries: [{ id: 1, purchase_links: [], acquisition: { available: false, provider: 'deezer', reason: 'disabled' } }] },
    'GET /api/events/1/tracks/1/candidates': { candidates: [{ content_id: 'long', title: 'Extended', artist: null, confidence: 99 }] },
  }))
  await look(wrapper, 'Mirage')
  expect(wrapper.get('.side-panel').text()).toContain('Deezer downloads are not turned on.')
  expect(wrapper.get('.side-panel a').attributes('href')).toContain('/settings/accounts')
  await press(wrapper, 'Pick another version')
  expect(wrapper.get('.side-panel').text()).toContain('Extended')
  wrapper.unmount()
})

test('a file no track uses any more is named after a choice, one click from its folder', async () => {
  let unlisted: { path: string; mark: string }[] = []
  const { wrapper, calls } = await open([eventTrack({ status: 'ambiguous', title: 'Mirage' })], {}, (state) => ({
    'GET /api/events/1/unlisted': () => ({ unlisted }),
    'GET /api/events/1/tracks/1/candidates': { candidates: [{ content_id: 'long', title: 'Extended', artist: null, confidence: 99 }] },
    'POST /api/events/1/tracks/1/match': () => setStatus(state, 1, 'matched'),
  }))
  expect(button(wrapper, '1 file outside the list')).toBeUndefined()
  unlisted = [{ path: '/Music/a/Mirage.mp3', mark: 'm1' }]
  const claims = () => calls.filter((call) => call.path.endsWith('/claim')).length
  const before = claims()
  await press(wrapper, 'Pick a version for 1 track')
  await wrapper.get('.side-panel [type="radio"]').setValue(true)
  await press(wrapper, 'Use it in Summer Set')
  await flushPromises()
  expect(claims()).toBe(before) // looking is enough: nothing is adopted behind the choice

  await press(wrapper, '1 file outside the list')
  expect(wrapper.get('.side-panel li').text()).toBe('Mirage.mp3')
  openedFolder.mockClear()
  await press(wrapper, 'Open the folder')
  expect(openedFolder).toHaveBeenCalled()

  // taken out of the folder: nothing left to show on return
  unlisted = []
  window.dispatchEvent(new Event('focus'))
  await flushPromises()
  expect(wrapper.find('.side-panel').exists()).toBe(false)
  wrapper.unmount()
})

/** Pastes one link, whose track enters the event, and waits for neither. */
const LINKS = '/api/events/1/link-imports'
const linkRoutes = (state: State, added: EventTrack) => ({
  [`POST ${LINKS}`]: { id: 'x', state: 'queued' },
  [`GET ${LINKS}/x`]: {
    id: 'x', state: 'ready', canonical_url: 'https://link/x',
    manifest: { title: 'x', entries: [{ entry_key: 'x', title: 'x', available: true }] },
  },
  [`POST ${LINKS}/x/commit`]: () => {
    state.tracks = [...state.tracks, added]
    return { added: 1 }
  },
})
async function pasteLink(wrapper: Shown) {
  await wrapper.get('.add form input').setValue('https://link/x')
  await wrapper.get('.add form').trigger('submit')
  await flushPromises()
}

test('a pasted track is shown at once; what the user does next is left alone', async () => {
  let slow = false
  let arrive = () => {}
  const { wrapper } = await open(
    [eventTrack({ id: 1, title: 'Alpha', status: 'missing' }), eventTrack({ id: 2, title: 'Beta', status: 'missing' })],
    {},
    (state) => ({
      ...linkRoutes(state, eventTrack({ id: 3, title: 'Gamma', status: 'missing' })),
      'GET /api/missing/event': async () => {
        if (slow) await new Promise<void>((resolve) => { arrive = resolve })
        return { entries: [] }
      },
    }),
  )
  slow = true
  await search(wrapper).setValue('beta')
  await pasteLink(wrapper)
  expect(activeRow(wrapper).attributes('data-id')).toBe('3')
  await search(wrapper).setValue('alpha')
  arrive()
  await flushPromises()
  expect(titles(wrapper)).toEqual(['Alpha'])
  wrapper.unmount()
})

test('a pasted track pushed out of sight comes back, unless the list was scrolled', async () => {
  const tracks = Array.from({ length: 60 }, (_, i) => eventTrack({ id: i + 1, title: `Song ${i + 1}`, status: 'applied' }))
  for (const scrolled of [false, true]) {
    let hold = false
    let arrive = () => {}
    const { wrapper } = await open(tracks, {}, (state) => ({
      ...linkRoutes(state, eventTrack({ id: 99, title: 'New', status: 'missing' })),
      'GET /api/missing/event': async () => {
        if (hold) await new Promise<void>((resolve) => { arrive = resolve })
        return { entries: [] }
      },
    }))
    hold = true
    const el = wrapper.get('.table-body').element
    await pasteLink(wrapper)
    const shownAt = el.scrollTop
    expect(shownAt).toBeGreaterThan(1000)
    // the field around the list grows: its height changes, not its offset
    Object.defineProperty(el, 'clientHeight', { value: 200, configurable: true })
    if (scrolled) el.scrollTop = 300
    arrive()
    await flushPromises()
    if (scrolled) expect(el.scrollTop).toBe(300)
    else expect(el.scrollTop).toBeLessThan(shownAt)
    wrapper.unmount()
  }
})

test('the folder is only searched for a track when none of the versions fits', async () => {
  const { wrapper, calls } = await open([
    eventTrack({ id: 1, status: 'ambiguous', title: 'Mirage' }),
    eventTrack({ id: 2, status: 'removed_upstream', prior_status: 'ready', title: 'Gone' }),
  ], {}, (state) => ({
    'GET /api/events/1/tracks/1/candidates': { candidates: [{ content_id: 'long', title: 'Extended', artist: null, confidence: 99 }] },
    'POST /api/events/1/tracks/1/match': () => setStatus(state, 1, 'missing'),
  }))
  const count = (end: string) => calls.filter((call) => call.path.endsWith(end)).length
  const [claims, looks] = [count('/claim'), count('/unlisted')]
  await press(wrapper, '1 left the playlist')
  await look(wrapper, 'Gone')
  await press(wrapper, 'Keep')
  expect([count('/claim'), count('/unlisted')]).toEqual([claims, looks + 1])
  await press(wrapper, 'Pick a version for 1 track')
  await press(wrapper, 'Mark as missing')
  await flushPromises()
  expect(count('/claim')).toBe(claims + 1)
  wrapper.unmount()
})

test('closing the downloads does not go back to the comparison of another track', async () => {
  const { wrapper } = await open([
    eventTrack({ id: 1, status: 'ambiguous', title: 'Mirage' }),
    eventTrack({ id: 2, status: 'acquisition_failed', title: 'Ondes' }),
  ], {}, () => ({
    'GET /api/missing/event': { entries: [{ id: 2, purchase_links: [], acquisition: { available: true, provider: 'deezer' } }] },
    'GET /api/events/1/tracks/1/candidates': { candidates: [{ content_id: 'long', title: 'Extended', artist: null, confidence: 99 }] },
  }))
  await look(wrapper, 'Mirage')
  if (button(wrapper, 'Compare')) await press(wrapper, 'Compare')
  await press(wrapper, 'Downloads')
  expect(button(wrapper, 'Back to the comparison')).toBeDefined()
  await activeRow(wrapper).trigger('keydown', { key: 'ArrowDown' })
  expect(activeRow(wrapper).attributes('data-id')).toBe('2')
  expect(button(wrapper, 'Back to the comparison')).toBeUndefined()
  await wrapper.get('[aria-label="Close the panel"]').trigger('click')
  expect(wrapper.find('.side-panel').exists()).toBe(false)
  wrapper.unmount()
})

test('a version ticked in the folded group is still in sight on return', async () => {
  const { wrapper } = await open([
    eventTrack({ id: 1, status: 'ambiguous', title: 'Mirage' }),
  ], {}, () => ({
    'GET /api/events/1/tracks/1/candidates': { candidates: [
      { content_id: 'near', title: 'Mirage', artist: null, confidence: 99 },
      { content_id: 'next', title: 'Mirages', artist: null, confidence: 60 },
      { content_id: 'far', title: 'Something else', artist: null, confidence: 12 },
    ] },
  }))
  await press(wrapper, 'Pick a version for 1 track')
  const group = () => wrapper.get<HTMLDetailsElement>('.side-panel details')
  expect(group().element.open).toBe(false)
  await group().get('[type="radio"]').setValue(true)
  await wrapper.get('[aria-label="Close the panel"]').trigger('click')
  await press(wrapper, 'Pick a version for 1 track')
  expect(group().element.open).toBe(true)
  expect(group().get<HTMLInputElement>('[type="radio"]').element.checked).toBe(true)
  wrapper.unmount()
})

test('what stops a Deezer download is said in words, for each cause', async () => {
  let reason = 'missing_arl'
  const { wrapper } = await open([eventTrack({ status: 'missing', title: 'Mirage' })], {}, () => ({
    'GET /api/missing/event': () => ({
      entries: [{ id: 1, purchase_links: [], acquisition: { available: false, provider: 'deezer', reason } }],
    }),
  }))
  await look(wrapper, 'Mirage')
  expect(wrapper.get('.side-panel').text()).toContain('Save your Deezer session in the settings.')
  wrapper.unmount()
  reason = 'component_not_installed'
  const again = await open([eventTrack({ status: 'missing', title: 'Mirage' })], {}, () => ({
    'GET /api/missing/event': () => ({
      entries: [{ id: 1, purchase_links: [], acquisition: { available: false, provider: 'deezer', reason } }],
    }),
  }))
  await look(again.wrapper, 'Mirage')
  expect(again.wrapper.get('.side-panel').text()).toContain('Install the Deezer add-on in the settings.')
  again.wrapper.unmount()
})

test('the list on the left is one stop for Tab, and choosing events keeps the keyboard in it', async () => {
  const others = [event(), event({ id: 2, name: 'Other' })]
  const { wrapper } = await open([], {}, () => ({
    'GET /api/events': { events: others },
    'GET /api/events/2': { ...others[1], tracks: [] },
    'GET /api/events/2/link-imports': { imports: [] },
  }))
  document.body.append(wrapper.element) // only what is in the page takes the keyboard
  const items = () => wrapper.findAll<HTMLElement>('.split-item')
  expect(items().filter(({ element }) => element.tabIndex === 0)).toHaveLength(1)
  const pick = wrapper.findAll('[role="menuitem"]').find((one) => one.text().startsWith('Select events'))!
  await pick.trigger('click')
  await flushPromises()
  expect(document.activeElement).toBe(items()[0].get('[type="checkbox"]').element)
  await press(wrapper, 'Done')
  expect(document.activeElement?.classList.contains('split-item')).toBe(true)
  wrapper.unmount()
})

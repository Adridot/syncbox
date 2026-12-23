import { flushPromises } from '@vue/test-utils'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'

import {
  type Shown,
  button,
  libraryTrack,
  press,
  refuse,
  show,
  stubEngine,
} from '../../__tests__/engine'
import type { LibraryTrack, Source } from '../../api/types'
import { useDownloadsStore } from '../../stores/downloads'
import { useStatusStore } from '../../stores/status'
import LibraryScreen from '../LibraryScreen.vue'

beforeEach(() => localStorage.clear())
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

const now = () => new Date().toISOString().slice(0, 19).replace('T', ' ')
const source = (id: number, name: string, over: Partial<Source> = {}): Source => ({
  id,
  spotify_playlist_id: '37i9dQZF1DXcBWIGoYBM5M',
  name,
  snapshot_id: null,
  tags: [],
  enabled: 1,
  status: 'synced',
  created_at: '2026-08-01 10:00:00',
  cover_url: null,
  last_synced_at: now(),
  ...over,
})
const TRACKS = [
  libraryTrack({ id: 1, title: 'Done', tags: ['House'] }),
  libraryTrack({ id: 2, title: 'Untagged', tags: ['House'], missing_tags: ['House'] }),
  libraryTrack({ id: 3, title: 'Lost', status: 'missing', content_id: null }),
  libraryTrack({ id: 4, title: 'Refused', status: 'ignored' }),
  libraryTrack({ id: 5, title: 'Departed', status: 'removed_from_source' }),
  libraryTrack({ id: 6, source_id: 2, title: 'New file', status: 'ready', content_id: null, tags: ['Pop', 'Party'] }),
]

async function open(
  routes: Parameters<typeof stubEngine>[0] = {},
  { sources = [source(2, 'Pop'), source(1, 'House')], tracks = TRACKS, connected = false } = {},
) {
  const state = { sources, tracks: structuredClone(tracks) }
  const calls = stubEngine({
    'GET /api/sources': () => ({ sources: [...state.sources] }),
    'GET /api/library/tracks': () => ({ tracks: structuredClone(state.tracks) }),
    'GET /api/mytags': { tags: [{ name: 'House', category: 'Genre' }, { name: 'Pop', category: 'Genre' }] },
    'GET /api/missing/library': { entries: [] },
    'POST /api/sources/sync': { results: [] },
    // as the engine does: a tag that is written is not missing any more
    'POST /api/library/apply': (body: Sent) => {
      write(state.tracks, body.review.tracks.map(({ id }) => id))
      return { imported: body.review.tracks.length, reclassified_missing: [] }
    },
    ...routes,
  })
  const wrapper = await show(LibraryScreen, {}, () => {
    useStatusStore().spotifyConnected = connected
  })
  return { wrapper, calls, state }
}
type Sent = { review: { tracks: Array<Pick<LibraryTrack, 'id' | 'tags' | 'missing_tags'>> } }
function write(tracks: LibraryTrack[], ids: number[]) {
  for (const track of tracks)
    if (ids.includes(track.id))
      Object.assign(track, { status: 'imported', tag_status: 'checked', missing_tags: [], current_tags: track.tags })
}
const titles = (wrapper: Shown) => wrapper.findAll('.v-rows .row .name').map((one) => one.text())
const item = (wrapper: Shown, name: string) =>
  wrapper.findAll('.split-item').find((one) => one.get('.name').text() === name)
async function turnTo(wrapper: Shown, name: string) {
  await item(wrapper, name)!.trigger('click')
  await flushPromises()
}
async function tick(wrapper: Shown, title: string) {
  await wrapper.findAll('.v-rows .row').find((row) => row.get('.name').text() === title)!.get('.tick').trigger('click')
}
const readAll = async (wrapper: Shown) => {
  await wrapper.get('[aria-label="Read all the playlists again"]').trigger('click')
  await flushPromises()
}
/** The button that writes waits for the end of a possible double click. */
async function confirm(wrapper: Shown) {
  await vi.waitFor(() =>
    expect(wrapper.get('.side-panel footer .btn-primary').attributes('disabled')).toBeUndefined())
  await wrapper.get('.side-panel footer .btn-primary').trigger('click')
  await flushPromises()
}
const sent = (calls: Awaited<ReturnType<typeof open>>['calls']) =>
  calls.filter((call) => call.path === '/api/library/apply')
    .map((call) => (call.body as Sent).review.tracks.map(({ id }) => id))
const accents = (wrapper: Shown) => wrapper.findAll('.btn-primary, .btn-play').map((one) => one.text())

/** 17 playlists: 11 clear additions in Disco Club, 41 tags to check in R&B
    Club, and Soul Club, that Spotify refuses once. */
const NAMES = ['Disco Club', 'R&B Club', 'Soul Club', 'Deep House', 'Balearic', 'Ambient', 'Italo Disco',
  'Tech House', 'Warm Up', 'Nu Disco', 'Late Night', 'UK Garage', 'French Touch', 'Downtempo', 'Funk',
  'Closing', 'Archives']
function reference() {
  const sources = NAMES.map((name, i) => source(i + 1, name, { tags: [i === 1 ? 'Problème' : name] }))
  const disco = Array.from({ length: 30 }, (_, i) => libraryTrack({
    id: i + 1, title: `Disco ${i + 1}`, artist: i % 2 ? 'Odd' : 'Even', content_id: `d${i}`, tags: ['Disco Club'],
    missing_tags: i < 11 ? ['Disco Club'] : [], current_tags: i < 11 ? ['House'] : ['House', 'Disco Club'],
  }))
  const rnb = Array.from({ length: 43 }, (_, i) => libraryTrack({
    id: 101 + i, source_id: 2, title: `Slow ${i + 1}`, content_id: `r${i}`, tags: ['Problème'],
    missing_tags: i < 41 ? ['Problème'] : [], current_tags: i < 41 ? ['R&B'] : ['Problème', 'R&B'],
  }))
  const quiet = NAMES.slice(2).map((name, i) =>
    libraryTrack({ id: 200 + i, source_id: i + 3, tags: [name], current_tags: [name] }))
  return { sources, tracks: [...disco, ...rnb, ...quiet] }
}

test('the reference case: one playlist fails, and it alone is read again', async () => {
  let refused = false
  const results = NAMES.map((_, i) => ({ source_id: i + 1, outcome: i === 2 ? 'failed' : 'unchanged', ...(i === 2 && { error: 'Service unavailable' }) }))
  const { wrapper, calls } = await open({
    'POST /api/sources/sync': { results, summary: { status: 'partial', synced: 16, total: 17 } },
    'POST /api/sources/3/sync': () => {
      if (refused) return {}
      refused = true
      return refuse(502, 'provider_unreachable')
    },
  }, reference())
  // only the playlists with something to do, the others one button away
  expect(wrapper.findAll('.split-item').map((one) => one.text())).toEqual([
    'All playlists41 tags to check, 11 to apply', 'Disco Club11 to apply', 'R&B Club41 tags to check',
  ])
  expect(wrapper.get('.split-foot').text()).toContain('15 playlists up to date')
  await press(wrapper, 'Show all')
  expect(wrapper.findAll('.split-item')).toHaveLength(18)
  await press(wrapper, 'Show less')

  await readAll(wrapper)
  const banner = () => wrapper.find('.unread')
  expect(banner().text()).toContain('Read 16 of 17 playlists. Syncbox could not read this playlist: Soul Club.')
  expect(item(wrapper, 'Soul Club')!.text()).toContain('Not read')
  // wherever one is, and the work goes on meanwhile
  await turnTo(wrapper, 'Disco Club')
  expect(button(wrapper, 'Review 11 additions to Disco Club')).toBeDefined()
  await press(wrapper, 'Read Soul Club again')
  expect(banner().text()).toContain('Check your internet connection')
  await press(wrapper, 'Read Soul Club again')
  expect(banner().exists()).toBe(false)
  expect(calls.filter((call) => call.path.endsWith('/sync')).map((call) => call.path)).toEqual([
    '/api/sources/sync', '/api/sources/3/sync', '/api/sources/3/sync',
  ])
})

test('the reference case: the clear additions and the doubtful tags never mix', async () => {
  const { wrapper, calls } = await open({}, reference())
  expect(wrapper.get('.meter').text()).toMatch(/41 tags to check.*11 to apply/)
  expect(titles(wrapper)[0]).toBe('Slow 1') // what needs most care comes first
  // even with every playlist on screen, only the clear ones can be sent
  expect(accents(wrapper)).toEqual(['Review 11 additions to Disco Club'])

  await turnTo(wrapper, 'R&B Club')
  expect(button(wrapper, 'Review 11')).toBeUndefined()
  expect(accents(wrapper)).toEqual([])
  expect(wrapper.get('.doubt').text()).toContain('41 tracks are waiting for the tag “Problème”, but most already have “R&B”.')
  // ticked by hand, they still do not go
  await wrapper.get('.table-head input').trigger('change')
  expect(wrapper.get('footer.next').text()).toContain('43 tracks selected')
  expect(button(wrapper, 'Review')).toBeUndefined()

  await turnTo(wrapper, 'Disco Club')
  await press(wrapper, 'Review 11 additions to Disco Club')
  const panel = wrapper.get('.side-panel').text()
  expect(panel).toContain('11 tracks get the tag “Disco Club”.')
  expect(panel).toMatch(/41 tags to check\s*· R&B Club/)
  // leaving takes the review with it
  await turnTo(wrapper, 'R&B Club')
  expect(wrapper.find('.side-panel').exists()).toBe(false)
  expect(sent(calls)).toEqual([])
})

test('the reference case: ticks made under a filter are what is sent, and each track is told', async () => {
  const world = reference()
  const { wrapper, calls, state } = await open({
    'POST /api/library/apply': (body: Sent) => {
      const ids = body.review.tracks.map(({ id }) => id)
      write(state.tracks, ids.filter((id) => id !== 3))
      Object.assign(state.tracks.find((track) => track.id === 3)!, { status: 'missing', content_id: null, tag_status: 'not_applicable' })
      return { imported: ids.length - 1, reclassified_missing: [3] }
    },
  }, world)
  await turnTo(wrapper, 'Disco Club')
  await wrapper.findAll('.meter .filter').find((one) => one.text() === '11 to apply')!.trigger('click')
  await wrapper.get('input[type="search"]').setValue('Even')
  await flushPromises()
  await tick(wrapper, 'Disco 1')
  await tick(wrapper, 'Disco 3')
  await tick(wrapper, 'Disco 5')
  const body = wrapper.get('.table-body')
  body.element.scrollTop = 900
  await body.trigger('scroll')
  await wrapper.get('input[type="search"]').setValue('Odd')
  await flushPromises()
  await tick(wrapper, 'Disco 2')
  expect(wrapper.get('footer.next').text()).toMatch(/4 tracks selected\s*3 out of view|4 tracks selected.*3 /)

  await press(wrapper, 'Review 4 additions to Disco Club')
  expect(wrapper.get('.side-panel').text()).toContain('3 out of view')
  expect(wrapper.get('.side-panel').text()).toMatch(/7 additions not included\s*· Disco Club/)
  await confirm(wrapper)
  expect(sent(calls)).toEqual([[1, 2, 3, 5]])

  const panel = wrapper.get('.side-panel')
  expect(panel.text()).toContain('3 tracks are up to date in Rekordbox.')
  expect(panel.get('[role="alert"]').text()).toContain('1 track was not applied')
  expect(panel.findAll('li').map((line) => line.text())).toEqual([
    expect.stringMatching(/Disco 3.*Not applied/),
    expect.stringMatching(/Disco 1.*Applied/),
    expect.stringMatching(/Disco 2.*Applied/),
    expect.stringMatching(/Disco 5.*Applied/),
  ])
  await press(wrapper, 'Close')
  expect(item(wrapper, 'Disco Club')!.text()).toContain('1 to find, 7 to apply')
  expect(button(wrapper, 'Review 7 additions to Disco Club')).toBeDefined() // the ticks went with the write
})

test('no row moves when tags are written or a file arrives, only when one asks', async () => {
  const { wrapper, state } = await open()
  expect(titles(wrapper)).toEqual(['Lost', 'Untagged', 'New file', 'Done'])
  await press(wrapper, 'Review 2 additions')
  await confirm(wrapper)
  expect(titles(wrapper)).toEqual(['Lost', 'Untagged', 'New file', 'Done'])
  Object.assign(state.tracks[2], { status: 'ready' })
  useDownloadsStore().finished++
  await flushPromises()
  expect(titles(wrapper)).toEqual(['Lost', 'Untagged', 'New file', 'Done'])
  await turnTo(wrapper, 'House')
  expect(titles(wrapper)).toEqual(['Lost', 'Done', 'Untagged'])
  await press(wrapper, '1 set aside')
  expect(titles(wrapper)).toEqual(['Refused'])
})

test('a wrong tag is settled in one click, or kept for good', async () => {
  const { wrapper, calls, state } = await open({
    'PATCH /api/sources/2': ({ tags }: { tags: string[] }) => {
      state.sources = state.sources.map((one) => (one.id === 2 ? { ...one, tags } : one))
      for (const track of state.tracks)
        if (track.source_id === 2)
          Object.assign(track, { tags, missing_tags: tags.filter((tag) => !track.current_tags.includes(tag)) })
      return state.sources[1]
    },
  }, reference())
  await turnTo(wrapper, 'R&B Club')
  await press(wrapper, 'Use “R&B”')
  expect(calls.find((call) => call.method === 'PATCH')).toMatchObject({ path: '/api/sources/2', body: { tags: ['R&B'] } })
  expect(wrapper.find('.doubt').exists()).toBe(false)
  expect(item(wrapper, 'R&B Club')!.text()).toContain('Up to date')
  wrapper.unmount()

  const kept = await open({}, reference())
  await turnTo(kept.wrapper, 'R&B Club')
  await press(kept.wrapper, 'Keep “Problème”')
  expect(button(kept.wrapper, 'Review 41 additions to R&B Club')).toBeDefined()
  kept.wrapper.unmount()
  // and it is not asked again at the next launch
  const later = await open({}, reference())
  expect(item(later.wrapper, 'R&B Club')!.text()).toContain('41 to apply')
  expect(localStorage.getItem('syncbox.place')).not.toContain('37i9dQZF1DXcBWIGoYBM5M')
})

test('the review says which tag goes where, and waits for Rekordbox to quit', async () => {
  const { wrapper, calls } = await open()
  const status = useStatusStore()
  status.rbOpen = true
  await press(wrapper, 'Review 2 additions') // it can be read, not confirmed
  expect(button(wrapper, 'Quit Rekordbox to apply')!.attributes('disabled')).toBeDefined()
  status.rbOpen = false
  await flushPromises()
  const panel = wrapper.get('.side-panel')
  expect(panel.text()).toContain('1 downloaded track joins your collection.')
  expect(panel.findAll('.tags li').map((line) => line.text())).toEqual([
    '1 track gets the tag “House”.', '1 track gets the tag “Pop”.', '1 track gets the tag “Party”.',
  ])
  await confirm(wrapper)
  expect(calls.find((call) => call.path === '/api/library/apply')!.body).toEqual({ review: { tracks: [
    { id: 2, status: 'matched', content_id: 'c1', staging_file_path: null, tags: ['House'], missing_tags: ['House'] },
    { id: 6, status: 'ready', content_id: null, staging_file_path: null, tags: ['Pop', 'Party'], missing_tags: [] },
  ] } })
  expect(wrapper.get('.side-panel').text()).toContain('2 tracks are up to date in Rekordbox.')
})

test('the second click of a double click never writes', async () => {
  vi.useFakeTimers()
  const { wrapper, calls } = await open()
  await press(wrapper, 'Review 2 additions')
  const write = () => wrapper.get('.side-panel footer .btn-primary')
  expect(write().attributes('disabled')).toBeDefined()
  await vi.advanceTimersByTimeAsync(600)
  void write().trigger('click')
  await write().trigger('click')
  await flushPromises()
  expect(sent(calls)).toHaveLength(1)
})

test('a plan that changed is refused, its difference shown, and a new one agreed to', async () => {
  let refused = false
  const { wrapper, calls, state } = await open({
    'POST /api/library/apply': (body: Sent) => {
      if (refused) {
        write(state.tracks, body.review.tracks.map(({ id }) => id))
        return { imported: 1, reclassified_missing: [] }
      }
      refused = true
      write(state.tracks, [2]) // someone gave it the tag in Rekordbox
      return refuse(409, 'stale_snapshot')
    },
  })
  await press(wrapper, 'Review 2 additions')
  await confirm(wrapper)
  const panel = () => wrapper.get('.side-panel')
  expect(panel().get('[role="alert"]').text()).toContain('Nothing was written')
  expect(panel().findAll('li').map((line) => line.text())).toEqual([expect.stringMatching(/Untagged.*Applied/)])
  expect(panel().find('footer').exists()).toBe(false)
  await press(wrapper, 'Review the new plan')
  await confirm(wrapper)
  expect(sent(calls)).toEqual([[2, 6], [6]])
})

test('a track that becomes ready elsewhere does not undo a review', async () => {
  const { wrapper, state } = await open({}, reference())
  await turnTo(wrapper, 'Disco Club')
  await press(wrapper, 'Review 11 additions')
  Object.assign(state.tracks.at(-1)!, { missing_tags: ['Archives'], current_tags: [] })
  useDownloadsStore().finished++
  await flushPromises()
  expect(wrapper.find('.side-panel .refused').exists()).toBe(false)
  Object.assign(state.tracks[0], { tags: ['Disco Club', 'Late'], missing_tags: ['Disco Club', 'Late'] })
  useDownloadsStore().finished++
  await flushPromises()
  expect(wrapper.get('.side-panel .refused').text()).toMatch(/Disco 1.*Other tags/)
})

test('the engine stops while writing: nothing is claimed, then the list tells', async () => {
  for (const written of [true, false]) {
    let down = false
    const { wrapper, calls, state } = await open({
      'GET /api/status': () => {
        if (down) throw new TypeError('connection refused')
        return {}
      },
      'POST /api/library/apply': () => {
        if (written) write(state.tracks, [2, 6])
        down = true
        throw new TypeError('connection reset')
      },
    })
    await press(wrapper, 'Review 2 additions')
    await confirm(wrapper)
    expect(wrapper.get('.side-panel [role="alert"]').text()).toContain('The outcome is unknown')
    down = false
    await useStatusStore().refresh() // the poll
    await flushPromises()
    expect(wrapper.get('.side-panel').text()).toContain(written ? '2 tracks are up to date' : 'Nothing was written')
    expect(sent(calls)).toHaveLength(1)
    wrapper.unmount()
  }
})

test('a write cut short is diagnosed, and its tracks are told apart until then', async () => {
  let pending = false
  const { wrapper } = await open({
    'POST /api/library/apply': () => {
      pending = true
      return refuse(409, 'link_recovery_required')
    },
    'POST /api/doctor/links/recover': { status: 'blocked' },
    'GET /api/status': () => (pending
      ? { link_recovery_pending: true, link_recovery: { state: 'blocked', kind: 'library', at: 'x', track_ids: [2] } }
      : {}),
  })
  await press(wrapper, 'Review 2 additions')
  await confirm(wrapper)
  expect(useStatusStore().diagnosing).toBe(true)
  expect(wrapper.find('.side-panel').exists()).toBe(false)
  expect(wrapper.findAll('.v-rows .row .status').map((one) => one.text())).toContain('To check')
  expect(button(wrapper, 'Review')).toBeUndefined()
})

test('nothing can be left while tags are on their way', async () => {
  let release = () => {}
  const { wrapper } = await open({
    'POST /api/library/apply': () =>
      new Promise((resolve) => (release = () => resolve({ imported: 2, reclassified_missing: [] }))),
  })
  await press(wrapper, 'Review 2 additions')
  await confirm(wrapper)
  expect(item(wrapper, 'House')!.attributes('disabled')).toBeDefined()
  await wrapper.get('.v-rows .row').trigger('click')
  await wrapper.get('.side-panel').trigger('keydown', { key: 'Escape' })
  expect(wrapper.get('.side-panel').text()).toContain('Tags to add')
  release()
  await flushPromises()
  expect(item(wrapper, 'House')!.attributes('disabled')).toBeUndefined()
})

test('the playlists are read by themselves once a day, and quietly', async () => {
  const offline = { 'POST /api/sources/sync': () => refuse(502, 'provider_unreachable') }
  const old = [source(1, 'House', { last_synced_at: '2026-01-01 10:00:00' }), source(2, 'New', { last_synced_at: null })]
  for (const [connected, sources, reads] of [
    [true, old, 1],
    [false, old, 0], // Spotify is not connected: nothing to ask
    [true, [...old, source(3, 'Pop')], 0], // read today
    [true, [], 0],
  ] as const) {
    const { wrapper, calls } = await open(offline, { sources: [...sources], connected })
    expect(calls.filter((call) => call.path === '/api/sources/sync')).toHaveLength(reads)
    expect(wrapper.find('.notice, .unread').exists()).toBe(false) // nobody asked: nothing to report
  }

  const { wrapper } = await open(offline)
  await readAll(wrapper)
  expect(wrapper.get('[role="alert"]').text()).toContain('Check your internet connection')
})

test('the daily reading adds at the end, and moves nothing one is reading', async () => {
  const old = [source(1, 'House', { last_synced_at: '2026-01-01 10:00:00' })]
  let release = () => {}
  const { wrapper, state } = await open({
    'POST /api/sources/sync': () => new Promise((resolve) => (release = () => resolve({ results: [] }))),
  }, { sources: old, tracks: TRACKS.slice(0, 3), connected: true })
  expect(titles(wrapper)).toEqual(['Lost', 'Untagged', 'Done'])
  write(state.tracks, [2])
  state.tracks.push(libraryTrack({ id: 9, title: 'Newcomer', status: 'missing', content_id: null }))
  release()
  await flushPromises()
  expect(titles(wrapper)).toEqual(['Lost', 'Untagged', 'Done', 'Newcomer'])
  await readAll(wrapper) // asked for: what is left to do comes first again
  release()
  await flushPromises()
  expect(titles(wrapper)).toEqual(['Lost', 'Newcomer', 'Done', 'Untagged'])
})

test('a playlist followed while the others are read is read next', async () => {
  let release = () => {}
  const followed = source(3, 'Fresh')
  const { wrapper, calls, state } = await open({
    'POST /api/sources/sync': () =>
      new Promise((resolve) => (release = () => resolve({ results: [] }))),
    'GET /api/spotify/playlists': {
      playlists: [{ spotify_playlist_id: 'x', name: 'Fresh', owner: 'me', tracks_total: 3, image_url: null }],
    },
    'POST /api/sources': () => {
      state.sources = [...state.sources, followed]
      return followed
    },
  })
  const reads = () => calls.filter((call) => call.path.endsWith('/sync')).map((call) => call.path)
  await readAll(wrapper)
  await press(wrapper, 'Follow a playlist')
  await wrapper.get('.modal [type="radio"]').setValue(true)
  await wrapper.get('.modal .btn-primary').trigger('click')
  await flushPromises()
  expect(reads()).toEqual(['/api/sources/sync'])
  expect(wrapper.get('h1').text()).toBe('Fresh')
  release()
  await flushPromises()
  expect(reads()).toEqual(['/api/sources/sync', '/api/sources/3/sync'])
})

test('a tag Rekordbox lost is named when the apply is refused', async () => {
  const { wrapper } = await open({
    'POST /api/library/apply': () => refuse(409, 'missing_tags', { tags: 'House' }),
  })
  await press(wrapper, 'Review 2 additions')
  await confirm(wrapper)
  expect(wrapper.get('.side-panel [role="alert"]').text()).toContain('does not have this tag any more: House.')
})

test('the tag of a playlist: its namesake is one click away', async () => {
  const { wrapper, calls } = await open()
  await turnTo(wrapper, 'House')
  const suggestion = wrapper.get('.hint .btn-secondary')
  expect(suggestion.text()).toBe('House')
  await suggestion.trigger('click')
  await flushPromises()
  expect(calls.find((call) => call.method === 'PATCH')).toMatchObject({
    path: '/api/sources/1',
    body: { tags: ['House'] },
  })
})

test('several tracks at once: set aside, or given other tags', async () => {
  const { wrapper, calls } = await open()
  const all = () => wrapper.get('.table-head input')
  expect(all().attributes('aria-label')).toBe('Select the 4 tracks shown')
  await all().trigger('change')
  await press(wrapper, 'Set 4 aside')
  expect(
    calls.filter((call) => call.path.endsWith('/ignore')).map((call) => call.path.split('/')[4]).sort(),
  ).toEqual(['1', '2', '3', '6'])

  await tick(wrapper, 'Untagged')
  // ticks never outlive the list they were made on
  await turnTo(wrapper, 'Pop')
  expect(button(wrapper, 'Change the tags')).toBeUndefined()
  await turnTo(wrapper, 'House')
  expect(wrapper.get('footer.next').text()).not.toContain('selected')
  await turnTo(wrapper, 'Pop')
  await tick(wrapper, 'New file')
  await press(wrapper, 'Change the tags of 1 track…')
  await wrapper.get('.modal select').setValue('House')
  await press(wrapper, 'Save')
  expect(calls.find((call) => call.path === '/api/library/tracks/tags')!.body).toEqual({
    track_ids: [6],
    add: ['House'],
    remove: [],
  })
})

test('one track: what Rekordbox has, what would be added, and every action on it', async () => {
  const { wrapper, calls } = await open({}, reference())
  const row = (title: string) => wrapper.findAll('.v-rows .row').find((one) => one.get('.name').text() === title)!
  await row('Slow 1').trigger('click')
  const panel = () => wrapper.get('.side-panel')
  expect(panel().text()).toMatch(/Playlist\s*R&B Club.*Tags in Rekordbox\s*R&B.*Tag on hold\s*Problème/)
  await press(wrapper, 'Open R&B Club') // where the question is
  expect(wrapper.find('.doubt').exists()).toBe(true)

  await turnTo(wrapper, 'Disco Club')
  await row('Disco 2').trigger('click')
  expect(panel().text()).toMatch(/Tags in Rekordbox\s*House.*Tags to add\s*Disco Club/)
  expect(accents(wrapper)).toEqual(['Review 1 addition']) // one accent on screen
  await panel().get('.link').trigger('click')
  await flushPromises()
  expect(calls.some((call) => call.path === '/api/library/tracks/2/ignore')).toBe(true)
  await press(wrapper, 'Review 1 addition')
  await confirm(wrapper)
  expect(sent(calls)).toEqual([[2]])
})

test('the keyboard: Tab reaches the row, arrows move, Space ticks, Return opens, Escape steps back', async () => {
  const { wrapper } = await open({}, reference())
  document.body.appendChild(wrapper.element)
  await turnTo(wrapper, 'Disco Club')
  window.dispatchEvent(new KeyboardEvent('keydown', { key: 'f', metaKey: true }))
  expect(document.activeElement).toBe(wrapper.get('input[type="search"]').element)
  await wrapper.get('input[type="search"]').trigger('keydown', { key: 'ArrowDown' })
  await flushPromises()
  const key = async (name: string) => {
    document.activeElement!.dispatchEvent(new KeyboardEvent('keydown', { key: name, bubbles: true }))
    await flushPromises()
  }
  const at = () => document.activeElement?.getAttribute('data-id')
  expect(at()).toBe('1')
  await key('ArrowDown')
  await key(' ')
  expect(at()).toBe('2')
  expect(wrapper.get('footer.next').text()).toContain('1 track selected')
  await key('Enter')
  expect(document.activeElement?.className).toContain('side-panel')
  await key('Escape')
  expect(at()).toBe('2')
  await key('Escape')
  expect(wrapper.get('footer.next').text()).not.toContain('selected')
  // one Tab from the search to the row: nothing of the list comes in between
  expect(wrapper.findAll('.row[tabindex="0"]')).toHaveLength(1)
  expect(wrapper.get('.table-head input').attributes('tabindex')).toBe('-1')
  wrapper.get('.row[tabindex="0"]').element.dispatchEvent(
    new KeyboardEvent('keydown', { key: 'a', metaKey: true, bubbles: true }))
  await flushPromises()
  expect(wrapper.get('footer.next').text()).toContain('30 tracks selected')
  wrapper.unmount()
})

test('a partial reading names failed and unattempted playlists even when new tracks arrived', async () => {
  const sources = [source(1, 'House'), source(2, 'Pop'), source(3, 'Party')]
  const { wrapper, calls, state } = await open({
    'POST /api/sources/sync': () => {
      state.tracks = [...TRACKS, libraryTrack({ id: 7, title: 'Added' })]
      return {
        summary: { status: 'partial', synced: 1, total: 3, failed: 1, not_attempted: 1 },
        results: [
          { source_id: 1, outcome: 'changed' },
          { source_id: 2, outcome: 'failed', error: 'quota', error_code: 'QUOTA_EXCEEDED' },
          { source_id: 3, outcome: 'not_attempted', error: 'spotify_api_error' },
        ],
      }
    },
  }, { sources })
  await readAll(wrapper)
  const report = wrapper.get('.unread').text()
  expect(report).toContain('Read 1 of 3 playlists.')
  expect(report).toContain('could not read this playlist: Pop.')
  expect(report).toContain('did not attempt to read Party.')
  expect(report).toContain('quota')
  expect(wrapper.get('.notice').text()).toContain('1 new track')
  expect(titles(wrapper)).toContain('Added')
  await press(wrapper, 'Read 2 playlists again')
  expect(calls.slice(-20).filter((call) => call.path.endsWith('/sync')).map((call) => call.path)).toEqual([
    '/api/sources/sync', '/api/sources/3/sync', '/api/sources/2/sync',
  ])
  expect(wrapper.find('.unread').exists()).toBe(false)
})

test('a failed batch keeps its summary and the reason for stopping', async () => {
  const { wrapper } = await open({
    'POST /api/sources/sync': () => refuse(502, 'provider_unreachable', {
      summary: { status: 'failed', synced: 0, total: 2, failed: 1, not_attempted: 1 },
      results: [
        { source_id: 1, outcome: 'failed', error: 'provider_unreachable' },
        { source_id: 2, outcome: 'not_attempted', error: 'provider_unreachable' },
      ],
    }),
  })
  await readAll(wrapper)
  const report = wrapper.get('.unread').text()
  expect(report).toContain('Read 0 of 2 playlists.')
  expect(report).toContain('Check your internet connection')
  expect(report).toContain('did not attempt to read Pop.')
})

test('unverified tags do not count as applied, ready or missing audio', async () => {
  const tracks = [
    libraryTrack({ id: 1, status: 'imported', tag_status: 'unavailable' }),
    libraryTrack({ id: 2, tag_status: 'missing_link' }),
  ]
  const { wrapper, calls } = await open({}, { tracks })
  expect(wrapper.get('.meter').text()).toContain('2 unverified')
  expect(button(wrapper, 'Review')).toBeUndefined()
  expect(calls.some((call) => call.path === '/api/missing/library')).toBe(false)
  expect(wrapper.text()).toContain('Tags not verified')
  expect(wrapper.text()).toContain('Rekordbox link unavailable')
})

test('what Syncbox can download is offered beside the review, never instead', async () => {
  const { wrapper, calls } = await open({
    'GET /api/missing/library': { entries: [{ id: 3, scope: 'library', purchase_links: [], relink_candidates: [], acquisition: { provider: 'deezer', available: true } }] },
    'POST /api/acquisition/jobs': { jobs: [] },
  })
  expect(accents(wrapper)).toEqual(['Review 2 additions'])
  await press(wrapper, 'Download 1 track via Deezer')
  expect(calls.some((call) => call.method === 'POST' && call.path.startsWith('/api/acquisition'))).toBe(true)
})

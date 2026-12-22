import { flushPromises } from '@vue/test-utils'
import { afterEach, expect, test, vi } from 'vitest'

import {
  type Shown,
  button,
  libraryTrack,
  press,
  refuse,
  show,
  stubEngine,
} from '../../__tests__/engine'
import type { Source } from '../../api/types'
import { useStatusStore } from '../../stores/status'
import LibraryScreen from '../LibraryScreen.vue'

afterEach(() => vi.unstubAllGlobals())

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
  const calls = stubEngine({
    'GET /api/sources': { sources },
    'GET /api/library/tracks': { tracks },
    'GET /api/mytags': { tags: [{ name: 'House', category: 'Genre' }, { name: 'Pop', category: 'Genre' }] },
    'GET /api/missing/library': { entries: [] },
    'POST /api/sources/sync': { results: [] },
    ...routes,
  })
  const wrapper = await show(LibraryScreen, {}, () => {
    useStatusStore().spotifyConnected = connected
  })
  return { wrapper, calls }
}
const titles = (wrapper: Shown) =>
  wrapper.findAll('.v-rows .row').map((row) => row.get('.title-line').text())

test('each playlist says what is left to do; a list starts with it', async () => {
  const { wrapper } = await open()
  expect(wrapper.findAll('.split-item').map((item) => item.text())).toEqual([
    'All playlists1 to find, 2 to apply',
    'House1 to find, 1 to apply',
    'Pop1 to apply',
  ])
  expect(titles(wrapper)).toEqual(['Untagged', 'Lost', 'New file', 'Done'])

  await press(wrapper, 'House')
  expect(titles(wrapper)).toEqual(['Untagged', 'Lost', 'Done'])
  await press(wrapper, 'Set aside')
  expect(titles(wrapper)).toEqual(['Refused'])
})

test('applying writes exactly what the button counts, and says which tag goes where', async () => {
  const { wrapper, calls } = await open({ 'POST /api/library/apply': { imported: 2 } })
  const status = useStatusStore()
  status.rbOpen = true
  await flushPromises()
  expect(button(wrapper, 'Quit Rekordbox to apply')!.attributes('disabled')).toBeDefined()
  status.rbOpen = false
  await flushPromises()

  await press(wrapper, 'Apply 2 to Rekordbox')
  const dialog = wrapper.get('.modal').text()
  expect(dialog).toContain('1 downloaded track joins your collection.')
  expect(wrapper.findAll('.modal li').map((line) => line.text())).toEqual([
    '1 track gets the tag “House”.',
    '1 track gets the tag “Pop”.',
    '1 track gets the tag “Party”.',
  ])
  await wrapper.get('.modal .btn-play').trigger('click')
  await flushPromises()
  expect(calls.find((call) => call.path === '/api/library/apply')!.body).toEqual({ track_ids: [2, 6] })
  expect(wrapper.get('.notice').text()).toBe('2 tracks are up to date in Rekordbox.')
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
    expect(wrapper.find('.notice').exists()).toBe(false) // nobody asked: nothing to report
  }

  const { wrapper } = await open(offline)
  await wrapper.get('[aria-label="Read all the playlists again"]').trigger('click')
  await flushPromises()
  expect(wrapper.get('[role="alert"]').text()).toContain('Check your internet connection')
})

test('a playlist Spotify refuses is named, the others are read', async () => {
  const { wrapper } = await open({
    'POST /api/sources/sync': { results: [{ source_id: 1, error: '404' }, { source_id: 2 }] },
  })
  await wrapper.get('[aria-label="Read all the playlists again"]').trigger('click')
  await flushPromises()
  expect(wrapper.get('[role="alert"]').text()).toContain('could not read this playlist: House.')
})

test('a playlist followed while the others are read is read next', async () => {
  let release = () => {}
  const followed = source(3, 'Fresh')
  const { wrapper, calls } = await open({
    'POST /api/sources/sync': () =>
      new Promise((resolve) => (release = () => resolve({ results: [] }))),
    'GET /api/spotify/playlists': {
      playlists: [{ spotify_playlist_id: 'x', name: 'Fresh', owner: 'me', tracks_total: 3, image_url: null }],
    },
    'POST /api/sources': followed,
  })
  const reads = () => calls.filter((call) => call.path.endsWith('/sync')).map((call) => call.path)
  await wrapper.get('[aria-label="Read all the playlists again"]').trigger('click')
  await press(wrapper, 'Follow a playlist')
  await wrapper.get('.modal [type="radio"]').setValue(true)
  await wrapper.get('.modal .btn-primary').trigger('click')
  await flushPromises()
  expect(reads()).toEqual(['/api/sources/sync'])
  release()
  await flushPromises()
  expect(reads()).toEqual(['/api/sources/sync', '/api/sources/3/sync'])
})

test('a tag Rekordbox lost is named when the apply is refused', async () => {
  const { wrapper } = await open({
    'POST /api/library/apply': () => refuse(409, 'missing_tags', { tags: 'House' }),
  })
  await press(wrapper, 'Apply 2 to Rekordbox')
  await wrapper.get('.modal .btn-play').trigger('click')
  await flushPromises()
  expect(wrapper.get('.modal [role="alert"]').text()).toContain('does not have this tag any more: House.')
})

test('the tag of a playlist: its namesake is one click away', async () => {
  const { wrapper, calls } = await open()
  await press(wrapper, 'House')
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
  await press(wrapper, 'Select')
  await press(wrapper, 'Select all 4 tracks')
  await press(wrapper, 'Set 4 aside')
  expect(
    calls.filter((call) => call.path.endsWith('/ignore')).map((call) => call.path.split('/')[4]),
  ).toEqual(['1', '2', '3', '6'])

  await press(wrapper, 'Select')
  await wrapper.findAll('.v-rows input')[0].setValue(true)
  // ticks never outlive the list they were made on
  await press(wrapper, 'Pop')
  expect(button(wrapper, 'Change the tags')!.attributes('disabled')).toBeDefined()
  await wrapper.get('.v-rows input').setValue(true)
  await press(wrapper, 'Change the tags of 1 track…')
  await wrapper.get('.modal select').setValue('House')
  await press(wrapper, 'Save')
  expect(calls.find((call) => call.path === '/api/library/tracks/tags')!.body).toEqual({
    track_ids: [6],
    add: ['House'],
    remove: [],
  })
})

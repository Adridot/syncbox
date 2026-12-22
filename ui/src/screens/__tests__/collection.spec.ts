import { flushPromises } from '@vue/test-utils'
import { afterEach, expect, test, vi } from 'vitest'

import { type Shown, button, press, refuse, show, stubEngine } from '../../__tests__/engine'
import type { DuplicateMember } from '../../api/types'
import { useStatusStore } from '../../stores/status'
import CollectionScreen from '../CollectionScreen.vue'

afterEach(() => vi.unstubAllGlobals())

async function open(check: string, routes: Parameters<typeof stubEngine>[0]) {
  const calls = stubEngine({
    'GET /api/collection/summary': { tracks: 1515, duplicates: 1, missing: 1, untagged: 1, metadata: 1 },
    ...routes,
  })
  const wrapper = await show(CollectionScreen, { check })
  return { wrapper, calls }
}
const sent = (calls: ReturnType<typeof stubEngine>, path: string) =>
  calls.filter((call) => call.path === path && call.method === 'POST').map((call) => call.body)
const act = async (wrapper: Shown) => {
  await wrapper.get('.btn-play').trigger('click')
  await flushPromises()
}

test('the screen opens on the first check that found something', async () => {
  let summary = { tracks: 1515, duplicates: 0, missing: 0, untagged: 2, metadata: 106 }
  const routes = {
    'GET /api/collection/summary': () => summary,
    'GET /api/untagged': { tracks: [] },
    'GET /api/mytags': { tags: [] },
  }
  const { wrapper } = await open('', routes)
  expect(wrapper.get('.total').text()).toBe('1515 tracks in Rekordbox')
  expect(wrapper.get('[aria-current="page"]').text()).toContain('No tag')
  expect(wrapper.get('.split-detail').text()).toContain('Every track has at least one tag.')

  summary = { tracks: 1515, duplicates: 0, missing: 0, untagged: 0, metadata: 0 }
  expect((await open('', routes)).wrapper.get('.empty h2').text()).toBe('Nothing to fix')
})

const copy = (content_id: string, over: Partial<DuplicateMember> = {}): DuplicateMember => ({
  content_id,
  title: 'Song',
  artist: 'Artist',
  duration_ms: 200_000,
  bit_rate: 320,
  file_path: `/music/${content_id}.mp3`,
  file_missing: false,
  play_count: 0,
  cue_count: 0,
  tags: [],
  ...over,
})

test('duplicates: the selected entry replaces the others without removing files', async () => {
  const { wrapper, calls } = await open('duplicates', {
    'GET /api/duplicates': {
      fingerprint: [['1700000000000000000', '4096']],
      groups: [
        {
          key: 'k',
          warning: false,
          blocked_reason: null,
          members: [copy('a'), copy('b', { play_count: 2, bit_rate: 192 }), copy('c')],
          keeper: { content_id: 'a', reason: 'quality' },
        },
      ],
    },
  })
  expect(wrapper.text()).toContain('All audio files stay on disk.')
  expect(wrapper.text()).toContain('The suggested copy has a higher bitrate.')
  const copies = wrapper.findAll<HTMLInputElement>('input[type="radio"]')
  expect(copies.map(({ element }) => element.checked)).toEqual([true, false, false])
  expect(wrapper.findAll('label.row')[1].text()).toContain('2 plays')

  await copies[1].setValue()
  await act(wrapper)
  expect(sent(calls, '/api/duplicates/resolve')).toEqual([
    {
      keeper_content_id: 'b',
      loser_content_ids: ['a', 'c'],
      fingerprint: [['1700000000000000000', '4096']],
    },
  ])
  expect(wrapper.get('.notice').text()).toBe('2 duplicates merged. All audio files kept.')

  await press(wrapper, 'Not duplicates')
  expect(sent(calls, '/api/duplicates/dismiss')).toEqual([{ group_key: 'k' }])
})

test('only an available copy with the group’s cue points can be kept', async () => {
  const { wrapper, calls } = await open('duplicates', {
    'GET /api/duplicates': {
      fingerprint: [['1', '4096']],
      groups: [{
        key: 'a|b|c',
        warning: false,
        blocked_reason: null,
        members: [copy('a', { cue_count: 3 }), copy('b'), copy('c', { file_missing: true })],
        keeper: { content_id: 'a', reason: 'cues' },
      }],
    },
  })
  const copies = wrapper.findAll<HTMLInputElement>('input[type="radio"]')
  const merge = wrapper.get('.btn-play')
  expect(wrapper.text()).toContain('Keep the copy with cue points.')
  await copies[1].setValue()
  expect(merge.attributes('disabled')).toBeDefined()
  expect(wrapper.text()).toContain('Select the copy with cue points')
  await copies[2].setValue()
  expect(merge.attributes('disabled')).toBeDefined()
  expect(wrapper.text()).toContain('The selected file is unavailable.')
  await act(wrapper)
  expect(sent(calls, '/api/duplicates/resolve')).toHaveLength(0)
  await copies[0].setValue()
  expect(merge.attributes('disabled')).toBeUndefined()
  await act(wrapper)
  expect(sent(calls, '/api/duplicates/resolve')).toHaveLength(1)
})

test.each([
  ['incompatible_metadata', 'track details conflict'],
  ['multiple_cued_tracks', 'Several copies have cue points'],
  ['no_available_file', 'No audio file is available'],
  ['cued_file_unavailable', 'copy with cue points is unavailable'],
  [undefined, 'Restart Syncbox'],
])('the merge is blocked with an explanation for %s', async (blocked_reason, message) => {
  const { wrapper, calls } = await open('duplicates', {
    'GET /api/duplicates': {
      fingerprint: [['1', '4096']],
      groups: [{
        key: 'a|b',
        warning: blocked_reason === 'incompatible_metadata',
        blocked_reason,
        members: [copy('a'), copy('b')],
        keeper: { content_id: 'a', reason: 'date' },
      }],
    },
  })
  expect(wrapper.text()).toContain(message)
  expect(wrapper.get('.btn-play').attributes('disabled')).toBeDefined()
  await act(wrapper)
  expect(sent(calls, '/api/duplicates/resolve')).toHaveLength(0)
})

test('tracks without a tag: only those given one are written', async () => {
  const track = (content_id: string, category: string) => ({ content_id, title: content_id, artist: null, category })
  const { wrapper, calls } = await open('untagged', {
    'GET /api/untagged': { tracks: [track('a', 'review'), track('b', 'dup_of_tagged')] },
    'GET /api/mytags': { tags: [{ name: 'House', category: 'Genre' }] },
  })
  expect(wrapper.find('.btn-play').exists()).toBe(false) // nothing picked, nothing to apply
  expect(wrapper.findAll('.row-note').map((note) => note.text())).toEqual([
    'Another copy of this track has tags.',
  ])
  await wrapper.get('select').setValue('House')
  expect(button(wrapper, 'Apply 1 to Rekordbox')).toBeDefined()
  await act(wrapper)
  expect(sent(calls, '/api/untagged/tag')).toEqual([{ tags: { a: ['House'] } }])
})

test('titles: what is unticked is left alone, the rest is written to the letter', async () => {
  const change = (content_id: string, field: string, after: string) => ({ content_id, field, before: '', after })
  const payload = [
    change('a', 'title', 'Song'),
    change('a', 'artist', 'Artist, Guest'),
    change('b', 'title', 'Voyage Voyage'),
    change('c', 'remixer', 'DJ X'),
  ]
  const { wrapper, calls } = await open('metadata', {
    'GET /api/smartfixes': {
      fingerprint: 'f1',
      payload,
      tracks: {
        a: { title: 'Song (feat. Guest)', artist: 'Artist' },
        b: { title: 'Voyage  Voyage', artist: 'Desireless' },
        c: { title: 'Tune (DJ X Remix)', artist: 'Zed' },
      },
    },
    'POST /api/smartfixes/execute': {},
  })
  const rows = wrapper.findAll('label.row')
  expect(rows.map((row) => row.text())).toEqual([
    'Artist - Song (feat. Guest)Artist, Guest - Song',
    // two texts that look alike need a word
    'Desireless - Voyage  VoyageDesireless - Voyage Voyage without the extra spaces and odd characters',
    'Zed - Tune (DJ X Remix)  Remixer: DJ X',
  ])
  await rows[0].get('input').setValue(false)
  expect(button(wrapper, 'Fix 2 tracks')).toBeDefined()
  await act(wrapper)
  expect(sent(calls, '/api/smartfixes/execute')).toEqual([{ payload: payload.slice(2), fingerprint: 'f1' }])
})

test('an entry whose file is gone leaves Rekordbox only after a clear question', async () => {
  const { wrapper, calls } = await open('missing', {
    'GET /api/missing/collection': {
      entries: [
        { scope: 'collection', id: '42', title: 'Lost', artist: 'Artist', file_path: '/x/lost.mp3', purchase_links: [], relink_candidates: [] },
      ],
    },
  })
  await press(wrapper, 'Remove from Rekordbox…')
  expect(wrapper.get('.modal').text()).toContain('Its cue points, its tags and its place in the playlists go with it.')
  expect(sent(calls, '/api/missing/collection/42/remove')).toHaveLength(0)
  await wrapper.get('.modal .btn-danger').trigger('click')
  await flushPromises()
  expect(sent(calls, '/api/missing/collection/42/remove')).toHaveLength(1)
})

test('nothing is written with Rekordbox open, nor on a list that is out of date', async () => {
  const { wrapper, calls } = await open('metadata', {
    'GET /api/smartfixes': {
      fingerprint: 'old',
      payload: [{ content_id: 'a', field: 'title', before: 'a ', after: 'a' }],
      tracks: { a: { title: 'a ', artist: null } },
    },
    'POST /api/smartfixes/execute': () => refuse(409, 'stale_snapshot'),
  })
  useStatusStore().rbOpen = true
  await flushPromises()
  expect(wrapper.get('.btn-play').attributes('disabled')).toBeDefined()
  useStatusStore().rbOpen = false
  await flushPromises()
  await act(wrapper)
  expect(wrapper.get('[role="alert"]').text()).toContain('Nothing was written')
  // and the list on screen is the new one
  expect(calls.filter((call) => call.path === '/api/smartfixes')).toHaveLength(2)
})

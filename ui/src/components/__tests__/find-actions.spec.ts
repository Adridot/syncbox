/* The ways to get a missing track, shared by the events, the library and the
   collection: buy it, download it, use a file, search by hand. */

import { flushPromises } from '@vue/test-utils'
import { afterEach, expect, test, vi } from 'vitest'

import { button, press, refuse, show, stubEngine } from '../../__tests__/engine'
import type { MissingEntry } from '../../api/types'
import { useStatusStore } from '../../stores/status'
import FindActions from '../FindActions.vue'
import UseFileModal from '../UseFileModal.vue'

const openExternal = vi.hoisted(() => vi.fn())
vi.mock('../../shell', async (real) => ({ ...(await real<object>()), openExternal }))
afterEach(() => vi.unstubAllGlobals())

const FILE = '/Music/_syncbox/inbox/ondes.wav'
const STATUS = 'POST /api/missing/event/7/status'
const BATCH = 'POST /api/acquisition/jobs/batch'
const entry = (over: Partial<MissingEntry> = {}): MissingEntry => ({
  scope: 'event',
  id: 7,
  title: 'Ondes',
  artist: 'Kaito Nord',
  purchase_links: [{ store: 'Beatport', url: 'https://www.beatport.com/search?q=Ondes' }],
  relink_candidates: [{ path: FILE, score: 90, format: 'wav', duration_s: 200 }],
  acquisition: { provider: 'deezer', available: true },
  ...over,
})

test('a shop opens in the browser, and nothing is asked of the engine', async () => {
  const calls = stubEngine({})
  const wrapper = await show(FindActions, { entry: entry() })
  await press(wrapper, 'Beatport')
  expect(openExternal).toHaveBeenCalledWith('https://www.beatport.com/search?q=Ondes')
  expect(calls).toEqual([])
})

test('a file is used for this track only; a refusal keeps the choice open', async () => {
  let refused = true
  const calls = stubEngine({ [STATUS]: () => (refused ? refuse(409, 'storage_unavailable') : {}) })
  const wrapper = await show(FindActions, { entry: entry() })
  await press(wrapper, 'Use a file')
  await press(wrapper, 'Use this file')
  expect(wrapper.text()).toContain('plug its disk back in')
  expect(wrapper.emitted('changed')).toBeUndefined()
  refused = false
  await press(wrapper, 'Use this file')
  expect(calls.at(-1)!.body).toEqual({ status: 'relinked', path: FILE })
  expect(wrapper.emitted('changed')).toHaveLength(1)
})

test('a download takes this track, or the recording picked by hand', async () => {
  const calls = stubEngine({
    'GET /api/acquisition/deezer/search': { results: [{ id: 1002, title: 'Ondes', artist: 'Kaito Nord' }] },
    [BATCH]: () => refuse(409, 'storage_unavailable'),
  })
  const asked = () => calls.filter(({ path }) => path.endsWith('/batch')).map(({ body }) => body.items)
  const wrapper = await show(FindActions, { entry: entry() })
  await press(wrapper, 'Download')
  expect(asked()).toEqual([[{ scope: 'event', row_id: 7 }]])
  await press(wrapper, 'Search on Deezer')
  await wrapper.get('.modal li .btn-secondary').trigger('click')
  await flushPromises()
  expect(asked()[1]).toEqual([{ scope: 'event', row_id: 7, deezer_track_id: 1002 }])
})

test('a link names one recording: no search takes its place', async () => {
  stubEngine({})
  const wrapper = await show(FindActions, { entry: entry({ source_provider: 'youtube' }) })
  expect(button(wrapper, 'Use a file')).toBeDefined()
  expect(button(wrapper, 'Search on Deezer')).toBeUndefined()
})

test('a file for a track of the collection is written in Rekordbox, never while it is open', async () => {
  const calls = stubEngine({})
  const wrapper = await show(UseFileModal, { entry: entry({ scope: 'collection', id: '4021' }) }, () => {
    useStatusStore().rbOpen = true
  })
  expect(wrapper.get('.btn-primary').attributes('disabled')).toBeDefined()
  useStatusStore().rbOpen = false
  await flushPromises()
  await press(wrapper, 'Use this file')
  expect(calls).toEqual([{ method: 'POST', path: '/api/missing/collection/4021/relink', body: { path: FILE } }])
  expect(wrapper.emitted('chosen')).toHaveLength(1)
})

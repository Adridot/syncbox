import { flushPromises } from '@vue/test-utils'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'

import { type Shown, button, event, eventTrack, press, refuse, show, stubEngine } from '../../__tests__/engine'
import type { EventLinkImport, LinkImportEntry } from '../../api/types'
import { usePlaceStore } from '../../stores/place'
import AddTracks from '../AddTracks.vue'

beforeEach(() => {
  localStorage.clear()
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
})
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

const ROOT = '/api/events/1/link-imports'
const entry = (key: string, over: Partial<LinkImportEntry> = {}): LinkImportEntry => ({
  entry_key: key,
  position: 0,
  provider: 'spotify',
  item_id: key,
  url: `https://link/${key}`,
  title: key,
  artist: 'Artist',
  available: true,
  ...over,
})
const ready = (id: string, entries: LinkImportEntry[], over = {}): EventLinkImport => ({
  id,
  event_id: 1,
  state: 'ready',
  source_provider: 'spotify',
  canonical_url: `https://link/${id}`,
  error: null,
  manifest: { title: `List ${id}`, resource_type: 'playlist', entries },
  result: null,
  ...over,
})

/** An engine that knows what is behind each link, by the last part of it. */
async function open(known: Record<string, LinkImportEntry[]>, routes: Parameters<typeof stubEngine>[0] = {}) {
  const calls = stubEngine({
    [`GET ${ROOT}`]: { imports: [] },
    [`POST ${ROOT}`]: ({ url }) => ({ id: url.split('/').pop(), state: 'queued' }),
    ...Object.fromEntries(
      Object.entries(known).flatMap(([id, entries]) => [
        [`GET ${ROOT}/${id}`, ready(id, entries)],
        [`POST ${ROOT}/${id}/commit`, ({ selected_keys }: { selected_keys: string[] }) => ({ added: selected_keys.length })],
      ]),
    ),
    ...routes,
  })
  const wrapper = await show(AddTracks, { eventId: 1 })
  return { wrapper, calls }
}
async function settle() {
  for (let turn = 0; turn < 6; turn++) {
    await flushPromises()
    await vi.advanceTimersByTimeAsync(500)
  }
  await flushPromises()
}
async function paste(wrapper: Shown, text: string) {
  await wrapper.get('form input').setValue(text)
  await wrapper.get('form').trigger('submit')
  await settle()
}

test('links to single tracks go straight in, even pasted together', async () => {
  const { wrapper, calls } = await open({ a: [entry('a')], b: [entry('b')] })
  await paste(wrapper, 'https://link/ahttps://link/b')

  expect(calls.filter((call) => call.path.endsWith('/commit')).map((call) => call.body)).toEqual([
    { selected_keys: ['a'], readd_keys: [] },
    { selected_keys: ['b'], readd_keys: [] },
  ])
  // counted together, and only the first one moves the list
  expect(wrapper.emitted('added')).toEqual([[1, true], [2, false]])
  expect(wrapper.findAll('.pasted')).toHaveLength(0) // nothing left to close
  await paste(wrapper, 'https://link/a')
  expect(wrapper.emitted('added')!.at(-1)).toEqual([1, true]) // another paste, another count
})

test('a playlist asks which tracks to take, and proposes those that can be added', async () => {
  const { wrapper, calls } = await open({
    list: [
      entry('new'),
      entry('there', { existing_status: 'applied' }),
      entry('gone', { available: false }),
      entry('twice', { repeated: true }),
      entry('before', { existing_status: 'removed' }),
    ],
  })
  await paste(wrapper, 'https://link/list')
  expect(calls.some((call) => call.path.endsWith('/commit'))).toBe(false)

  const ticked = () =>
    wrapper.findAll<HTMLInputElement>('li input').map(({ element }) => element.checked)
  expect(ticked()).toEqual([true, false, false, false, false])
  expect(button(wrapper, 'Add 1 track')).toBeDefined()

  // the ones taken out earlier come back only when asked for
  const before = wrapper.findAll('li input')[4]
  expect(before.attributes('disabled')).toBeDefined()
  await wrapper.get('.pasted .check input').setValue(true)
  await before.setValue(true)
  await press(wrapper, 'Add 2 tracks')
  expect(calls.at(-1)!.body).toEqual({ selected_keys: ['new', 'before'], readd_keys: ['before'] })
})

test('a long playlist is unticked, then ticked, in one go', async () => {
  const { wrapper } = await open({ list: [entry('a'), entry('b'), entry('c', { available: false })] })
  await paste(wrapper, 'https://link/list')
  const ticked = () => wrapper.findAll<HTMLInputElement>('li input').map(({ element }) => element.checked)
  expect(ticked()).toEqual([true, true, true, false])
  await wrapper.get('li input').trigger('change')
  expect(ticked()).toEqual([false, false, false, false])
  await wrapper.get('li input').trigger('change')
  expect(ticked()).toEqual([true, true, true, false])
})

test('a track removed earlier comes back when its own link is pasted', async () => {
  const { wrapper, calls } = await open({ a: [entry('a', { existing_status: 'removed' })] })
  await paste(wrapper, 'https://link/a')
  expect(calls.at(-1)!.body).toEqual({ selected_keys: ['a'], readd_keys: ['a'] })
})

test('a track already in the event says so instead of being added twice', async () => {
  const { wrapper, calls } = await open({ a: [entry('a', { existing_status: 'ready' })] })
  await paste(wrapper, 'https://link/a')
  expect(calls.some((call) => call.path.endsWith('/commit'))).toBe(false)
  expect(wrapper.get('.pasted').text()).toBe('Artist - a is already in this event.')
})

test('a YouTube link with a video and a playlist asks which one', async () => {
  const { wrapper, calls } = await open(
    { v: [entry('v')] },
    {
      [`POST ${ROOT}`]: ({ choice }) =>
        choice ? { id: 'v', state: 'queued' } : refuse(400, 'invalid_request', { message: 'video_or_playlist_choice_required' }),
    },
  )
  await paste(wrapper, 'https://link/v')
  expect(wrapper.find('[role="alert"]').exists()).toBe(false) // a question, not an error
  await press(wrapper, 'The video')
  await settle()
  expect(calls.filter((call) => call.path === ROOT && call.method === 'POST').at(-1)!.body.choice).toBe('track')
  expect(wrapper.emitted('added')).toEqual([[1, true]])
})

test('a link that fails says why, can be tried again, and leaves the others alone', async () => {
  let up = false
  const { wrapper } = await open(
    { good: [entry('good')] },
    {
      [`GET ${ROOT}/bad`]: () =>
        up ? ready('bad', [entry('bad')]) : ready('bad', [], { state: 'failed', manifest: null, error: 'provider_rate_limited' }),
      [`POST ${ROOT}/bad/retry`]: { id: 'bad', state: 'queued' },
      [`POST ${ROOT}/bad/commit`]: { added: 1 },
    },
  )
  await paste(wrapper, 'https://link/bad https://link/good')
  expect(wrapper.emitted('added')).toEqual([[1, true]])
  expect(wrapper.get('[role="alert"]').text()).toContain('The site asks to slow down.')

  up = true
  await press(wrapper, 'Try again')
  await settle()
  expect(wrapper.emitted('added')).toEqual([[1, true], [1, true]])
  expect(wrapper.find('[role="alert"]').exists()).toBe(false)
})

test('pasting again a link that failed tries it again, in its place', async () => {
  let up = false
  const { wrapper, calls } = await open(
    { good: [entry('good')] },
    { [`POST ${ROOT}`]: () => (up ? { id: 'good', state: 'queued' } : refuse(503, 'engine_busy')) },
  )
  await paste(wrapper, 'https://link/good')
  expect(wrapper.findAll('.pasted.refused')).toHaveLength(1)
  expect(wrapper.find('[aria-label="Remove this link: https://link/good"]').exists()).toBe(true)
  up = true
  await paste(wrapper, 'https://link/good')
  expect(wrapper.findAll('.pasted')).toHaveLength(0)
  // the same request, whether or not the engine got the first one
  const tokens = calls.filter((call) => call.method === 'POST' && call.path === ROOT).map((call) => call.body.request_token)
  expect(tokens).toEqual([tokens[0], tokens[0]])
})

test('links pasted before leaving are shown again, never added without a click', async () => {
  const { wrapper, calls } = await open(
    { a: [entry('a')] },
    { [`GET ${ROOT}`]: { imports: [ready('a', [], { manifest: null }), ready('old', [], { state: 'committed' })] } },
  )
  await settle()
  expect(calls.some((call) => call.path.endsWith('/commit'))).toBe(false)
  expect(wrapper.findAll('.pasted')).toHaveLength(1)
  await press(wrapper, 'Add 1 track')
  expect(wrapper.emitted('added')).toEqual([[1, true]])
})

test('a refused link stays, even after leaving, until it is corrected in place', async () => {
  const night = event()
  const routes = {
    [`GET ${ROOT}`]: { imports: [] },
    [`POST ${ROOT}`]: ({ url }: { url: string }) =>
      url.endsWith('track/')
        ? refuse(400, 'invalid_request', { message: 'unsupported_music_resource' })
        : { id: url.split('/').pop(), state: 'queued' },
    ...Object.fromEntries(['a', 'b'].flatMap((id) => [
      [`GET ${ROOT}/${id}`, ready(id, [entry(id)])],
      [`POST ${ROOT}/${id}/commit`, { added: 1 }],
    ])),
  }
  const mountIt = () => show(AddTracks, { eventId: 1 }, () => usePlaceStore().visit(night, [night]))
  stubEngine(routes)
  const first = await mountIt()
  await paste(first, 'https://link/track/ https://link/a')
  expect(first.emitted('added')).toEqual([[1, true]]) // the good one did not wait
  expect(first.get('[role="alert"]').text()).toContain('Paste a link to a track')
  first.unmount()

  const calls = stubEngine(routes)
  const second = await mountIt()
  await settle()
  expect(second.find('[role="alert"]').exists()).toBe(false) // known already: not announced again
  const field = second.get<HTMLInputElement>('.refused input')
  expect(field.element.value).toBe('https://link/track/')
  await field.setValue('https://link/b')
  await press(second, 'Try again')
  await settle()
  expect(calls.filter((call) => call.path.endsWith('/commit')).map((call) => call.path)).toEqual([`${ROOT}/b/commit`])
  expect(second.findAll('.pasted')).toHaveLength(0)
  second.unmount()

  const third = await mountIt()
  await settle()
  expect(third.findAll('.pasted')).toHaveLength(0)
})

test('two pastes in a row keep the order of the links, and an addition already made is not made twice', async () => {
  let slow = false
  const { wrapper, calls } = await open({ a: [entry('a')], b: [entry('b')], c: [entry('c')] }, {
    // the first link takes longer to read than those after it
    [`GET ${ROOT}/a`]: () => {
      const answer = ready('a', [entry('a')], slow ? { state: 'resolving', manifest: null } : {})
      slow = false
      return answer
    },
    // the confirmation of an earlier attempt never reached the screen
    [`GET ${ROOT}/c`]: ready('c', [entry('c')], { state: 'committed', result: { added: 1 } }),
  })
  slow = true
  await wrapper.get('form input').setValue('https://link/a')
  await wrapper.get('form').trigger('submit')
  await paste(wrapper, 'https://link/b https://link/c')
  await settle()
  expect(calls.filter((call) => call.path.endsWith('/commit')).map((call) => call.path)).toEqual([
    `${ROOT}/a/commit`, `${ROOT}/b/commit`,
  ])
  expect(wrapper.emitted('added')).toEqual([[1, true], [2, false], [3, false]])
  expect(wrapper.findAll('.pasted')).toHaveLength(0)
})

test('what is kept on this Mac is the least there is, and goes with Spotify', async () => {
  const night = event()
  const spotify = 'https://open.spotify.com/playlist/private'
  stubEngine({
    [`GET ${ROOT}`]: { imports: [ready('list', [], { manifest: null })] },
    [`GET ${ROOT}/list`]: ready('list', [entry('x'), entry('y')]),
    [`POST ${ROOT}`]: () => refuse(503, 'engine_busy'),
  })
  const wrapper = await show(AddTracks, { eventId: 1 }, () => {
    const place = usePlaceStore()
    place.visit(night, [night])
    place.stay(1, eventTrack({ title: 'Riviera' }))
  })
  await paste(wrapper, `${spotify} https://link/a`)
  await paste(wrapper, 'my secret password')
  expect(wrapper.findAll('.refused')).toHaveLength(3)
  const kept = () => JSON.parse(localStorage.getItem('syncbox.place')!).events[1]
  expect(kept().links).toEqual([
    { importId: 'list' },
    { url: spotify, token: expect.any(String) },
    { url: 'https://link/a', token: expect.any(String) },
  ])

  usePlaceStore().forgetSpotify()
  await flushPromises()
  expect(kept().links).toEqual([{ importId: 'list' }, { url: 'https://link/a', token: expect.any(String) }])
  expect(wrapper.findAll('.refused')).toHaveLength(2)
  // the track itself is still there, and found again by its title
  const untied = eventTrack({ title: 'Riviera', spotify_track_id: null })
  expect(usePlaceStore().trackIn(1, [untied])).toEqual({ id: 1, gone: '' })
})

test('a link pasted while the engine restarts is kept, and one it lost can be sent again', async () => {
  const night = event()
  const mountIt = () => show(AddTracks, { eventId: 1 }, () => usePlaceStore().visit(night, [night]))
  const busy = () => refuse(503, 'engine_busy')
  stubEngine({ [`GET ${ROOT}`]: busy, [`POST ${ROOT}`]: busy })
  const first = await mountIt()
  await paste(first, 'https://link/a')
  first.unmount()

  // accepted, then the engine goes back to a backup from before
  let lost = true
  stubEngine({
    [`GET ${ROOT}`]: { imports: [] },
    [`POST ${ROOT}`]: { id: 'a', state: 'queued' },
    [`GET ${ROOT}/a`]: () => (lost ? refuse(404, 'not_found') : ready('a', [entry('a')])),
    [`POST ${ROOT}/a/commit`]: { added: 1 },
  })
  const second = await mountIt()
  await settle()
  expect(second.get<HTMLInputElement>('.refused input').element.value).toBe('https://link/a')
  const kept = JSON.parse(localStorage.getItem('syncbox.place')!).events[1].links
  expect(kept).toEqual([{ url: 'https://link/a', token: expect.any(String) }])
  lost = false
  await press(second, 'Try again')
  await settle()
  expect(second.emitted('added')).toEqual([[1, true]])
})

test('the answer of the engine was lost: the same request brings back one row, not two', async () => {
  const night = event()
  let lost = true
  const calls = stubEngine({
    [`GET ${ROOT}`]: () => ({ imports: lost ? [] : [ready('list', [], { manifest: null })] }),
    [`GET ${ROOT}/list`]: ready('list', [entry('x'), entry('y')]),
    [`POST ${ROOT}`]: () => (lost ? refuse(503, 'engine_busy') : { id: 'list', state: 'ready' }),
  })
  const mountIt = () => show(AddTracks, { eventId: 1 }, () => usePlaceStore().visit(night, [night]))
  const first = await mountIt()
  await paste(first, 'https://link/list')
  first.unmount()
  lost = false
  const second = await mountIt()
  await settle()
  expect(second.findAll('.pasted')).toHaveLength(1)
  const tokens = calls.filter((call) => call.method === 'POST').map((call) => call.body.request_token)
  expect(tokens).toEqual([tokens[0], tokens[0]])
})

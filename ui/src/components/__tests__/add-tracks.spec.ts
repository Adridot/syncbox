import { flushPromises } from '@vue/test-utils'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'

import { type Shown, button, event, press, refuse, show, stubEngine } from '../../__tests__/engine'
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
  expect(wrapper.emitted('added')).toEqual([[1], [1]])
  expect(wrapper.findAll('.link')).toHaveLength(0) // nothing left to close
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
  await wrapper.get('.link .check input').setValue(true)
  await before.setValue(true)
  await press(wrapper, 'Add 2 tracks')
  expect(calls.at(-1)!.body).toEqual({ selected_keys: ['new', 'before'], readd_keys: ['before'] })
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
  expect(wrapper.get('.link').text()).toBe('Artist - a is already in this event.')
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
  expect(wrapper.emitted('added')).toEqual([[1]])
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
  expect(wrapper.emitted('added')).toEqual([[1]])
  expect(wrapper.get('[role="alert"]').text()).toContain('The site asks to slow down.')

  up = true
  await press(wrapper, 'Try again')
  await settle()
  expect(wrapper.emitted('added')).toEqual([[1], [1]])
  expect(wrapper.find('[role="alert"]').exists()).toBe(false)
})

test('links pasted before leaving are shown again, never added without a click', async () => {
  const { wrapper, calls } = await open(
    { a: [entry('a')] },
    { [`GET ${ROOT}`]: { imports: [ready('a', [], { manifest: null }), ready('old', [], { state: 'committed' })] } },
  )
  await settle()
  expect(calls.some((call) => call.path.endsWith('/commit'))).toBe(false)
  expect(wrapper.findAll('.link')).toHaveLength(1)
  await press(wrapper, 'Add 1 track')
  expect(wrapper.emitted('added')).toEqual([[1]])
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
  expect(first.emitted('added')).toEqual([[1]]) // the good one did not wait
  expect(first.get('[role="alert"]').text()).toContain('Paste a link to a track')
  first.unmount()

  const calls = stubEngine(routes)
  const second = await mountIt()
  await settle()
  const field = second.get<HTMLInputElement>('[role="alert"] input')
  expect(field.element.value).toBe('https://link/track/')
  await field.setValue('https://link/b')
  await press(second, 'Try again')
  await settle()
  expect(calls.filter((call) => call.path.endsWith('/commit')).map((call) => call.path)).toEqual([`${ROOT}/b/commit`])
  expect(second.findAll('.link')).toHaveLength(0)
  second.unmount()

  const third = await mountIt()
  await settle()
  expect(third.findAll('.link')).toHaveLength(0)
})

test('two pastes in a row keep the order of the links, and an addition already made is not made twice', async () => {
  const { wrapper, calls } = await open({ a: [entry('a')], b: [entry('b')], c: [entry('c')] }, {
    // the confirmation of an earlier attempt never reached the screen
    [`GET ${ROOT}/c`]: ready('c', [entry('c')], { state: 'committed', result: { added: 1 } }),
  })
  await wrapper.get('form input').setValue('https://link/a')
  await wrapper.get('form').trigger('submit')
  await paste(wrapper, 'https://link/b https://link/c')
  await settle()
  expect(calls.filter((call) => call.path.endsWith('/commit')).map((call) => call.path)).toEqual([
    `${ROOT}/a/commit`, `${ROOT}/b/commit`,
  ])
  expect(wrapper.emitted('added')).toEqual([[1], [1], [1]])
  expect(wrapper.findAll('.link')).toHaveLength(0)
})

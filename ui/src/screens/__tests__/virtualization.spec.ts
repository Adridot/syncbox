/* A long list keeps a page of rows in the document, whatever its length; what
   acts on "all" acts on the data; and coming back to a screen changes nothing
   on it when nothing changed. */

import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, expect, test, vi } from 'vitest'
import { KeepAlive, type VNode, defineComponent, h, nextTick, ref } from 'vue'
import { RouterView, createMemoryHistory } from 'vue-router'

import { event, eventTrack, libraryTrack, press, show, stubEngine } from '../../__tests__/engine'
import { i18n } from '../../i18n'
import { createAppRouter, router } from '../../router'
import EventsScreen from '../EventsScreen.vue'
import LibraryScreen from '../LibraryScreen.vue'

afterEach(() => vi.unstubAllGlobals())

const N = 3000
const stubLibrary = () =>
  stubEngine({
    'GET /api/sources': { sources: [{ id: 1, name: 'Big', tags: [], last_synced_at: null }] },
    'GET /api/library/tracks': {
      tracks: Array.from({ length: N }, (_, i) =>
        libraryTrack({ id: i + 1, title: `Track ${i + 1}`, missing_tags: ['House'] }),
      ),
    },
    'GET /api/mytags': { tags: [] },
  })

test('3000 tracks, a page of rows; "all" still means all of them', async () => {
  const calls = stubLibrary()
  const wrapper = await show(LibraryScreen)
  const rows = wrapper.findAll('.table-body .row')
  expect(rows.length).toBeGreaterThan(0)
  expect(rows.length).toBeLessThan(100)

  await wrapper.get('.table-head input').trigger('change')
  await press(wrapper, `Review ${N} additions of the tag “House”`)
  await vi.waitFor(() => expect(wrapper.get('.side-panel footer button').attributes('disabled')).toBeUndefined())
  await wrapper.get('.side-panel footer button').trigger('click')
  await flushPromises()
  const applied = calls.find((call) => call.path === '/api/library/apply')!.body.review.tracks.map(
    (track: { id: number }) => track.id,
  )
  expect(applied).toHaveLength(N)
  expect(applied).toContain(N) // far below the page on screen
})

test('leaving and coming back: same place, same ticks, not one change on screen', async () => {
  stubLibrary()
  const shown = ref(true)
  const Host = defineComponent(
    () => () => h(KeepAlive, null, [shown.value ? h(LibraryScreen) : null]),
  )
  const pinia = createPinia()
  setActivePinia(pinia)
  const wrapper = mount(Host, { global: { plugins: [pinia, i18n, router] } })
  await flushPromises()

  await wrapper.get('.v-rows .tick').trigger('click')
  const body = wrapper.get('.table-body')
  body.element.scrollTop = 500
  const before = body.html()

  shown.value = false
  await nextTick()
  shown.value = true
  await nextTick()
  expect(wrapper.get('.table-body').html()).toBe(before) // no "loading" in between
  await flushPromises()
  expect(wrapper.get('.table-body').html()).toBe(before)
  expect(wrapper.get('.table-body').element.scrollTop).toBe(500)
  expect(wrapper.text()).toContain('1 track selected')
})

test('a fast tab switch captures the position before the scroll event fires', async () => {
  stubLibrary()
  const tabs = createAppRouter(createMemoryHistory())
  const Host = defineComponent(() => () => h(RouterView, null, {
    default: ({ Component }: { Component: VNode }) => h(KeepAlive, null, [Component]),
  }))
  await tabs.push('/library')
  const wrapper = mount(Host, { global: { plugins: [createPinia(), i18n, tabs] } })
  await flushPromises()
  const list = wrapper.get('.table-body').element
  list.scrollTop = 3500
  await tabs.push('/events')
  await nextTick()
  // Browsers reset the scroll position of a detached element.
  list.scrollTop = 0
  await tabs.push('/library')
  await flushPromises()
  expect(wrapper.get('.table-body').element.scrollTop).toBe(3500)
  wrapper.unmount()
})

test('an event works the same way, and its active row is there wherever the list is', async () => {
  const tracks = Array.from({ length: 10_000 }, (_, i) =>
    eventTrack({ id: i + 1, title: `Set ${i + 1}`, status: i === 7000 ? 'ready' : 'applied' }),
  )
  stubEngine({
    'GET /api/events': { events: [event({ counts: { ready: 1, applied: 9999 } })] },
    'GET /api/events/1': { tracks },
    'GET /api/events/1/link-imports': { imports: [] },
    'POST /api/events/1/claim': { claimed: [] },
  })
  const wrapper = await show(EventsScreen)
  const rows = wrapper.findAll('.v-rows .row')
  expect(rows.length).toBeGreaterThan(0)
  expect(rows.length).toBeLessThan(100)
  // Tab goes to it, even though the page on screen is the first one
  expect(wrapper.get('.row[tabindex="0"]').text()).toContain('Set 7001')
  document.body.appendChild(wrapper.element)
  for (const [key, id] of [['End', '10000'], ['Home', '1'], ['End', '10000']]) {
    await wrapper.get('.row[tabindex="0"]').trigger('keydown', { key })
    await flushPromises()
    expect(document.activeElement?.getAttribute('data-id')).toBe(id)
    expect(wrapper.findAll('.v-rows .row').length).toBeLessThan(100)
  }
  wrapper.unmount()
})

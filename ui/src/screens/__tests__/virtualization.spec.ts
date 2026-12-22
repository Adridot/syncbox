/* A long list keeps a page of rows in the document, whatever its length; what
   acts on "all" acts on the data; and coming back to a screen changes nothing
   on it when nothing changed. */

import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, expect, test, vi } from 'vitest'
import { KeepAlive, defineComponent, h, nextTick, ref } from 'vue'

import { event, eventTrack, libraryTrack, press, show, stubEngine } from '../../__tests__/engine'
import { i18n } from '../../i18n'
import { router } from '../../router'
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

  await press(wrapper, 'Select')
  await press(wrapper, `Select all ${N} tracks`)
  await press(wrapper, 'Done')
  await press(wrapper, `Apply ${N} to Rekordbox`)
  await wrapper.get('.modal .btn-play').trigger('click')
  await flushPromises()
  const applied = calls.find((call) => call.path === '/api/library/apply')!.body.track_ids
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

  await press(wrapper as never, 'Select')
  await wrapper.get('.v-rows input').setValue(true)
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
  expect(wrapper.text()).toContain('Set 1 aside')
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
})

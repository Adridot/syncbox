import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, expect, test, vi } from 'vitest'

import App from '../../App.vue'
import { requestConsent } from '../../api/client'
import { refuse, show, stubEngine } from '../../__tests__/engine'
import { i18n } from '../../i18n'
import { router } from '../../router'
import EventsScreen from '../../screens/EventsScreen.vue'
import PerformancesScreen from '../../screens/PerformancesScreen.vue'
import { useSettingsStore } from '../../stores/settings'
import { useStatusStore } from '../../stores/status'
import BackendDownOverlay from '../BackendDownOverlay.vue'

afterEach(() => vi.unstubAllGlobals())

const press = async (key: string, code = '') => {
  window.dispatchEvent(new KeyboardEvent('keydown', { key, code, metaKey: true, cancelable: true }))
  await flushPromises()
}

test('no screen shows, and none asks anything, before the engine answers', async () => {
  const calls = stubEngine({})
  const wrapper = await show(App)
  expect(wrapper.find('.screen').exists()).toBe(false)
  expect(calls).toEqual([])

  useStatusStore().loaded = true
  await flushPromises()
  expect(wrapper.find('.screen').exists()).toBe(true)
  wrapper.unmount()
})

test('the settings and the downloads are read when the engine answers, even late', async () => {
  const calls = stubEngine({
    'GET /api/settings': { rekordbox_db_path: '', storage_root: '', language: 'en' },
  })
  const wrapper = await show(App)
  expect(calls).toEqual([])
  useStatusStore().$patch({ loaded: true, backendDown: false })
  await flushPromises()
  expect(useSettingsStore().setupOpen).toBe(true)
  expect(calls.some((call) => call.path === '/api/acquisition/jobs')).toBe(true)
  wrapper.unmount()
})

test('first run lets the user skip both folders and Spotify, even with the guide open', async () => {
  const calls = stubEngine({
    'GET /api/events': { events: [] },
    'GET /api/settings': { rekordbox_db_path: '', storage_root: '', language: 'en' },
    'PUT /api/settings': () => refuse(400, 'invalid_request'),
  })
  const wrapper = await show(App, {}, () => { useStatusStore().loaded = true })
  const setup = wrapper.get('.setup')
  const disclosures = setup.findAll<HTMLDetailsElement>('details')
  expect(disclosures.map(({ element }) => element.open)).toEqual([false, false])
  for (const { element } of disclosures) element.open = true
  expect(setup.get('ol').text()).toContain('http://127.0.0.1:8765/callback')
  expect(setup.find('.scroll footer').exists()).toBe(false)
  await setup.get('footer button').trigger('click')
  expect(wrapper.find('.setup').exists()).toBe(false)
  expect(calls.some(({ path }) => path.startsWith('/api/spotify'))).toBe(false)
  wrapper.unmount()
})

test('an interrupted write is named, explained, checked on request, and its outcome told until read', async () => {
  const recovery = {
    state: 'blocked', reason: 'audio_unavailable', kind: 'event', at: '2026-12-22 20:00:00',
    event_id: 1, name: 'Maud & Léo', tracks: 7, track_ids: [1], titles: ['Riviera', 'Ondes'],
  }
  let status: object = { link_recovery_pending: true, link_recovery: recovery }
  let proven = false
  const calls = stubEngine({
    'GET /api/status': () => ({ rb_open: false, spotify_connected: false, ...status }),
    'GET /api/settings': { rekordbox_db_path: '/db', storage_root: '/music', language: 'en' },
    'GET /api/events': { events: [] },
    'POST /api/doctor/links/recover': () => {
      if (!proven) return { status: 'blocked' }
      status = { link_recovery: { ...recovery, state: 'repaired', reason: null } }
      return { status: 'repaired' }
    },
  })
  const wrapper = await show(App)
  await useStatusStore().refresh()
  await flushPromises()
  const alert = wrapper.get('.no-folders[role="alert"]')
  expect(alert.text()).toContain('Sending “Maud & Léo”, 7 tracks')
  expect(alert.text()).toContain('Outcome unknown')

  await alert.get('button').trigger('click')
  const modal = () => wrapper.get('.modal')
  expect(modal().text()).toContain('Riviera, Ondes and 5 more')
  expect(modal().text()).toContain('Plug its disk back in')
  expect(modal().text()).not.toContain('go back to the backup') // the drive can still prove it
  useStatusStore().recovery = { ...recovery, reason: 'collection_changed' } as never
  await flushPromises()
  expect(modal().find('a[href*="backups"]').exists()).toBe(true)

  // the same dialog from the settings
  await wrapper.get('.modal .btn-secondary').trigger('click')
  await router.push('/settings/general')
  await flushPromises()
  await wrapper.findAll('.form button').find((one) => one.text() === 'Diagnosis')!.trigger('click')
  await modal().get('.btn-primary').trigger('click')
  await flushPromises()
  expect(modal().text()).toMatch(/Checked at .*the outcome is still unknown/)
  proven = true
  await modal().get('.btn-primary').trigger('click')
  await flushPromises()
  expect(calls.filter((call) => call.method === 'POST').map((call) => call.path))
    .toEqual(Array(2).fill('/api/doctor/links/recover'))
  expect(modal().text()).toContain('sent nothing again')
  expect(wrapper.find('.no-folders[role="alert"]').exists()).toBe(false)
  await wrapper.get('.modal .btn-secondary').trigger('click')
  const told = wrapper.get('.outcome')
  expect(told.attributes('data-tone')).toBe('info')
  await told.get('button').trigger('click')
  await useStatusStore().refresh()
  await flushPromises()
  expect(wrapper.find('.outcome').exists()).toBe(false)
  await router.push('/events')
  wrapper.unmount()
})

test('the title bar drags the window; screens, overlays and dialogs never do', async () => {
  stubEngine({})
  const wrapper = await show(App)
  useStatusStore().$patch({ loaded: true, backendDown: true })
  useSettingsStore().setupOpen = true
  void requestConsent('anlz')
  await flushPromises()

  // "deep": from anywhere in the bar but its links and buttons (Tauri's own rule)
  expect(wrapper.get('.titlebar').attributes('data-tauri-drag-region')).toBe('deep')
  for (const part of ['.screen', '.down', '.setup .page', '.modal'])
    expect(wrapper.get(part).element.closest('[data-tauri-drag-region]'), part).toBeNull()
  // the keyboard stays on the first-run page: what it covers is out of reach
  for (const part of ['.titlebar', '.main'])
    expect(wrapper.get(part).attributes('inert'), part).toBe('true')
  wrapper.unmount()
})

test('switching screens keeps each cached instance on its own route', async () => {
  stubEngine({
    'GET /api/events': { events: [] },
    'GET /api/settings': { storage_root: '/music', rekordbox_db_path: '/db', language: 'en' },
    'GET /api/performances': { performances: [] },
  })
  await router.push('/events')
  const wrapper = await show(App, {}, () => { useStatusStore().loaded = true })
  const events = wrapper.getComponent(EventsScreen).element
  await router.push('/performances')
  await flushPromises()
  expect(wrapper.findComponent(PerformancesScreen).exists()).toBe(true)
  await router.push('/events')
  await flushPromises()
  expect(wrapper.getComponent(EventsScreen).element).toBe(events)
  wrapper.unmount()
})

test('⌘1 to ⌘4 open the places, ⌘, the settings', async () => {
  stubEngine({})
  const wrapper = await show(App)
  for (const [key, path] of [
    ['2', '/performances'],
    ['3', '/library'],
    ['4', '/collection'],
    [',', '/settings'],
    ['1', '/events'],
  ]) {
    await press(key)
    expect(router.currentRoute.value.path, key).toBe(path)
  }

  // a French keyboard gives a letter or a sign where the digits are
  await press('"', 'Digit3')
  expect(router.currentRoute.value.path).toBe('/library')
  await press('&', 'Digit1')
  expect(router.currentRoute.value.path).toBe('/events')

  // an open dialog would be left alone above another screen
  const dialog = document.body.appendChild(document.createElement('div'))
  dialog.setAttribute('aria-modal', 'true')
  await press('2')
  expect(router.currentRoute.value.path).toBe('/events')
  dialog.remove()
  wrapper.unmount()
})

test('what nothing can prove is looked at track by track, then accepted', async () => {
  const recovery = {
    state: 'blocked', reason: 'collection_changed', kind: 'event', at: '2026-12-22 21:00:00',
    event_id: 1, name: 'Maud & Léo', tracks: 2, track_ids: [1, 2], titles: ['Mirage', 'Riviera'],
  }
  const file = { title: 'Riviera', artist: 'Lumen', file: 'riviera.wav', duration_ms: 479000, file_missing: false }
  let status: object = { link_recovery_pending: true, link_recovery: recovery }
  let token = 'first'
  const calls = stubEngine({
    'GET /api/status': () => ({ rb_open: false, spotify_connected: false, ...status }),
    'GET /api/settings': { rekordbox_db_path: '/db', storage_root: '/music', language: 'en' },
    'GET /api/events': { events: [] },
    'GET /api/doctor/links/review': () => ({
      kind: 'event', keeper: null, token,
      rows: [
        { id: '1', title: 'Mirage', artist: 'Nora Venn', duration_ms: 268000, state: 'untagged', found: file },
        { id: '2', title: 'Riviera', artist: 'Lumen', duration_ms: 479000, state: 'applied', found: file },
      ],
    }),
    'POST /api/doctor/links/accept': (body) => {
      if (body.token !== 'second') {
        token = 'second'
        return refuse(409, 'stale_snapshot')
      }
      status = { link_recovery: { ...recovery, state: 'accepted', reason: null, kept: 1, left: 1 } }
      return { status: 'accepted' }
    },
  })
  const wrapper = await show(App)
  await useStatusStore().refresh()
  useStatusStore().diagnosing = true
  await flushPromises()
  const modal = () => wrapper.get('.modal')
  const accept = () => modal().get('.btn-primary')
  await modal().findAll('button').find((one) => one.text() === 'Look at them one by one')!.trigger('click')
  await flushPromises()

  // Mirage: right, leave. Riviera: right, leave.
  const radio = (n: number) => modal().findAll<HTMLInputElement>('[type="radio"]')[n].element
  // a track without its tag is not linked: that one is answered already
  expect([radio(0).disabled, radio(1).checked]).toEqual([true, true])
  expect([radio(2).checked, radio(3).checked]).toEqual([false, false])
  expect(accept().attributes('disabled')).toBeDefined()
  await modal().findAll('[type="radio"]')[2].setValue(true)
  expect(modal().text()).toContain('2 / 2 looked at')
  await accept().trigger('click')
  await flushPromises()
  // something else moved in Rekordbox: the same tracks keep their answers
  expect(modal().get('[role="alert"]').text()).toContain('Nothing was accepted')
  await accept().trigger('click')
  await flushPromises()
  expect(calls.filter((call) => call.path.endsWith('/accept')).at(-1)?.body)
    .toEqual({ token: 'second', choices: { 1: false, 2: true } })
  expect(modal().text()).toContain('Confirmed: 1. Left as they were: 1. Nothing was written')
  expect(wrapper.find('.no-folders[role="alert"]').exists()).toBe(false)
  wrapper.unmount()
})

test('the engine stops: the keyboard goes to the button that restarts it, then back', async () => {
  const opener = document.body.appendChild(document.createElement('button'))
  opener.focus()
  const pinia = createPinia()
  setActivePinia(pinia)
  const down = mount(BackendDownOverlay, { global: { plugins: [pinia, i18n] }, attachTo: document.body })
  expect(document.activeElement).toBe(down.get('button').element)
  down.unmount()
  await flushPromises()
  expect(document.activeElement).toBe(opener)
  opener.remove()
})

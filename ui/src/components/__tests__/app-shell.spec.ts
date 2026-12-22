import { flushPromises } from '@vue/test-utils'
import { afterEach, expect, test, vi } from 'vitest'

import App from '../../App.vue'
import { requestConsent } from '../../api/client'
import { stubEngine, show } from '../../__tests__/engine'
import { router } from '../../router'
import { useSettingsStore } from '../../stores/settings'
import { useStatusStore } from '../../stores/status'

afterEach(() => vi.unstubAllGlobals())

const press = async (key: string) => {
  window.dispatchEvent(new KeyboardEvent('keydown', { key, metaKey: true, cancelable: true }))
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

test('a pending recovery stays visible until the engine confirms it is resolved', async () => {
  let pending = true
  stubEngine({
    'GET /api/status': () => ({ rb_open: false, spotify_connected: false, link_recovery_pending: pending }),
    'GET /api/settings': { rekordbox_db_path: '/db', storage_root: '/music', language: 'en' },
    'GET /api/events': { events: [] },
  })
  const wrapper = await show(App)
  await useStatusStore().refresh()
  await flushPromises()
  const alert = wrapper.get('.no-folders[role="alert"]')
  expect(alert.text()).toContain('Writes are paused')
  expect(alert.get('a').attributes('href')).toContain('/settings/general')
  pending = false
  await useStatusStore().refresh()
  await flushPromises()
  expect(wrapper.find('.no-folders[role="alert"]').exists()).toBe(false)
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

  // an open dialog would be left alone above another screen
  const dialog = document.body.appendChild(document.createElement('div'))
  dialog.setAttribute('aria-modal', 'true')
  await press('2')
  expect(router.currentRoute.value.path).toBe('/events')
  dialog.remove()
  wrapper.unmount()
})

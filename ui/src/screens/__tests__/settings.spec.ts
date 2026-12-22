import { flushPromises } from '@vue/test-utils'
import { afterEach, expect, test, vi } from 'vitest'

import { type Shown, button, press, refuse, show, stubEngine } from '../../__tests__/engine'
import { usePlaceStore } from '../../stores/place'
import { useSettingsStore } from '../../stores/settings'
import { useStatusStore } from '../../stores/status'
import SettingsScreen from '../SettingsScreen.vue'

afterEach(() => vi.unstubAllGlobals())

const STORED = {
  spotify_client_id: '',
  rekordbox_db_path: '~/Library/Pioneer/rekordbox/master.db',
  storage_root: '/gone/away',
  backup_retention: 20,
  language: '',
  deezer_acquisition_enabled: false,
  web_audio_enabled: false,
}
const services = (over = {}) => ({
  enabled: false,
  has_arl: false,
  component: { installed: false, size: 61_000_000 },
  web_audio: { enabled: false, component: { installed: false, size: 140_000_000 } },
  ...over,
})

async function open(section: string, routes: Parameters<typeof stubEngine>[0] = {}) {
  const calls = stubEngine({
    'GET /api/settings': STORED,
    'PUT /api/settings': (body) => ({ ...STORED, ...body }),
    'GET /api/acquisition/deezer': services(),
    'GET /api/status': { rb_open: false, spotify_connected: false },
    ...routes,
  })
  const wrapper = await show(SettingsScreen, { section })
  await useSettingsStore().load()
  await flushPromises()
  return { wrapper, calls }
}
const asked = (calls: ReturnType<typeof stubEngine>, method: string, path: string) =>
  calls.filter((call) => call.method === method && call.path === path)
const boxes = (wrapper: Shown) => wrapper.findAll<HTMLInputElement>('input[type="checkbox"]')

test('a folder is only "found" once the engine has opened it', async () => {
  const { wrapper } = await open('folders', {
    'PUT /api/settings': (body) =>
      body.storage_root ? refuse(400, 'invalid_request', { message: 'not found' }) : { ...STORED, ...body },
  })
  const database = wrapper.get('#rekordbox_db_path-help')
  const music = wrapper.get('#storage_root-help')
  expect(database.text()).toContain('Found.')
  // stored, and gone since: a tick would be a lie
  expect(music.text()).toContain('No folder at this place. Plug its disk back in')
  expect(music.text()).not.toContain('Found.')
  expect(wrapper.get('#storage_root').attributes('aria-invalid')).toBe('true')
})

test('Spotify connects once its client id is there; the steps are spelled out', async () => {
  const { wrapper } = await open('accounts')
  expect(button(wrapper, 'Connect')!.attributes('disabled')).toBeDefined()
  expect(wrapper.get('details').attributes('open')).toBeDefined()
  // to the character: Spotify refuses anything else
  expect(wrapper.get('ol .path').text()).toBe('http://127.0.0.1:8765/callback')
  await wrapper.get('#client-id').setValue('abc')
  expect(button(wrapper, 'Connect')!.attributes('disabled')).toBeUndefined()
})

test('leaving Spotify says what goes with it, and asks', async () => {
  const { wrapper, calls } = await open('accounts')
  useStatusStore().spotifyConnected = true
  await flushPromises()
  await press(wrapper, 'Disconnect…')
  expect(wrapper.get('.modal').text()).toContain('are deleted from Syncbox, as Spotify requires')
  expect(asked(calls, 'DELETE', '/api/spotify/session')).toHaveLength(0)
  await press(wrapper, 'Disconnect and delete')
  expect(asked(calls, 'DELETE', '/api/spotify/session')).toHaveLength(1)
  expect(usePlaceStore().spotifyLeft).toBe(1) // the links kept on this Mac go too
  expect(useStatusStore().spotifyConnected).toBe(false)
})

test('a download service: turned on, then its add-on, then its session', async () => {
  let state = services()
  const { wrapper, calls } = await open('accounts', {
    'GET /api/acquisition/deezer': () => state,
    'PUT /api/settings': (body) => {
      state = services({ enabled: true })
      return { ...STORED, ...body }
    },
    'POST /api/acquisition/component/install': () =>
      (state = services({ enabled: true, component: { installed: true } })),
    'PUT /api/acquisition/deezer/arl': () =>
      (state = services({ enabled: true, has_arl: true, component: { installed: true } })),
  })
  // off: nothing to install, nothing to fill in
  expect(button(wrapper, 'Install it')).toBeUndefined()
  await boxes(wrapper)[0].setValue(true)
  await flushPromises()
  expect(asked(calls, 'PUT', '/api/settings').at(-1)!.body).toEqual({ deezer_acquisition_enabled: true })
  expect(wrapper.text()).toContain('This needs an add-on (61 MB).')

  await press(wrapper, 'Install it')
  expect(wrapper.text()).not.toContain('This needs an add-on')
  await wrapper.get('#deezer-session').setValue(' secret ')
  await wrapper.get('#deezer-session').trigger('submit')
  await flushPromises()
  expect(asked(calls, 'PUT', '/api/acquisition/deezer/arl')[0].body).toEqual({ arl: 'secret' })
  expect(wrapper.find('#deezer-session').exists()).toBe(false) // it never comes back on screen
  expect(wrapper.text()).toContain('Session saved.')
})

test('a service that cannot be turned on goes back to off, and says why', async () => {
  const { wrapper } = await open('accounts', {
    'PUT /api/settings': () => refuse(400, 'invalid_request', { message: 'disk full' }),
  })
  await boxes(wrapper)[1].setValue(true)
  await flushPromises()
  expect(boxes(wrapper).map(({ element }) => element.checked)).toEqual([false, false])
  expect(wrapper.get('[role="alert"]').text()).toBe('disk full')
})

test('an add-on that cannot be had on this Mac offers no button', async () => {
  const { wrapper } = await open('accounts', {
    'GET /api/acquisition/deezer': services({
      web_audio: { enabled: true, component: { installed: false, reason: 'unsupported_platform' } },
    }),
  })
  expect(button(wrapper, 'Install it')).toBeUndefined()
  expect(wrapper.text()).toContain('need a Mac with an Apple chip')
})

test('backups: what each one came before, how much they take, and the way back', async () => {
  const backups = [
    { name: 'rekordbox-db-20261018-213000', size_bytes: 61e6, reason: 'event_apply', coherent: true, verification: 'unchecked' },
    { name: 'rekordbox-db-20260701-090000', size_bytes: 61e6, reason: null, coherent: false, verification: 'unavailable' },
  ]
  const { wrapper, calls } = await open('backups', {
    'GET /api/doctor/backups': { backups },
    [`POST /api/doctor/backups/${backups[0].name}/restore`]: {},
  })
  expect(wrapper.text()).toContain('2 backups, 122 MB')
  const [recent, old] = wrapper.findAll('.form li')
  expect(recent.text()).toContain('Sunday, October 18')
  expect(recent.text()).toContain('Before applying an event')
  expect(old.text()).toContain('Restore unavailable')
  expect(old.find('button').exists()).toBe(false)
  expect(wrapper.get('#retention-help').text()).toContain('48 hours, 30 days, 12 weeks and 12 months that had backups')

  await press(wrapper, 'Verify and restore…')
  expect(wrapper.get('.modal').text()).toContain('verifies the backup before restoring it')
  useStatusStore().rbOpen = true
  await flushPromises()
  expect(wrapper.get('.modal .btn-play').attributes('disabled')).toBeDefined()
  useStatusStore().rbOpen = false
  await flushPromises()
  await wrapper.get('.modal .btn-play').trigger('click')
  await flushPromises()
  expect(calls.some((call) => call.path.endsWith('/restore'))).toBe(true)
  expect(wrapper.get('.notice').text()).toContain('Rekordbox and Syncbox are back to Sunday, October 18')

  const kept = wrapper.get('#retention')
  await kept.setValue('0')
  await kept.trigger('change')
  expect(asked(calls, 'PUT', '/api/settings').at(-1)!.body).toEqual({ backup_retention: 0 })
})

test('only usable backup pairs offer a restore, even when both files are listed', async () => {
  const backups = ['invalid', 'unavailable', 'verified'].map((verification, index) => ({
    name: `rekordbox-db-20260701-09000${index}`,
    size_bytes: 100,
    reason: null,
    coherent: true,
    verification,
    verified: verification === 'verified',
  }))
  const { wrapper } = await open('backups', { 'GET /api/doctor/backups': { backups } })
  const [invalid, unavailable, verified] = wrapper.findAll('.form li')
  expect(invalid.text()).toContain('Invalid backup')
  expect(invalid.find('button').exists()).toBe(false)
  expect(unavailable.find('button').exists()).toBe(false)
  expect(verified.get('button').text()).toBe('Go back…')
})

test('the log opens on its last lines', async () => {
  const { wrapper } = await open('general', {
    'GET /api/doctor/logs': { path: '/logs/syncbox.log', lines: ['first', 'last'] },
  })
  const details = wrapper.get('details')
  ;(details.element as HTMLDetailsElement).open = true
  await details.trigger('toggle')
  await flushPromises()
  expect(wrapper.get('pre').text()).toBe('last\nfirst')
})

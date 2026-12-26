import { flushPromises } from '@vue/test-utils'
import { afterEach, expect, test, vi } from 'vitest'

import { i18n } from '../../i18n'
import { type Shown, button, press, refuse, show, stubEngine } from '../../__tests__/engine'
import { usePlaceStore } from '../../stores/place'
import { useSettingsStore } from '../../stores/settings'
import { useStatusStore } from '../../stores/status'
import SettingsScreen from '../SettingsScreen.vue'

const picked = vi.hoisted(() => ({ path: '' }))
vi.mock('@tauri-apps/plugin-dialog', () => ({ open: async () => picked.path, save: async () => picked.path }))

afterEach(() => {
  vi.useRealTimers()
  i18n.global.locale.value = 'en'
  vi.unstubAllGlobals()
})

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

test('a clipboard refusal offers manual copy and a later successful copy clears the warning', async () => {
  const writeText = vi.fn().mockRejectedValueOnce(new Error('denied')).mockResolvedValue(undefined)
  vi.stubGlobal('navigator', { clipboard: { writeText } })
  const { wrapper } = await open('accounts')
  await press(wrapper, 'Copy')
  expect(wrapper.text()).toContain('Clipboard unavailable')
  expect(wrapper.text()).not.toContain('Copied')
  await press(wrapper, 'Copy')
  expect(writeText).toHaveBeenCalledWith('http://127.0.0.1:8765/callback')
  expect(wrapper.text()).toContain('Copied')
  expect(wrapper.text()).not.toContain('Clipboard unavailable')
})

test('a failed initial service read is visible and can be retried', async () => {
  let failed = true
  const { wrapper } = await open('accounts', {
    'GET /api/acquisition/deezer': () => failed ? refuse(500, 'internal_error') : services(),
  })
  expect(wrapper.get('[role="alert"]').text()).toBeTruthy()
  failed = false
  await press(wrapper, 'Try again')
  expect(boxes(wrapper)).toHaveLength(2)
  expect(wrapper.find('[role="alert"]').exists()).toBe(false)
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

test('leaving Spotify with a write unsettled says that the playlists stay', async () => {
  const { wrapper } = await open('accounts', { 'DELETE /api/spotify/session': { playlists_kept: true } })
  useStatusStore().spotifyConnected = true
  await flushPromises()
  await press(wrapper, 'Disconnect…')
  await press(wrapper, 'Disconnect and delete')
  expect(wrapper.get('[role="alert"]').text()).toContain('stay until the interrupted write is settled')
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
  expect(wrapper.get('[role="alert"]').text()).toBe('Syncbox could not do it. Technical detail: disk full')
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

const GOOD = 'rekordbox-db-20261018-213000'
const backup = (over = {}) => ({
  name: GOOD, size_bytes: 61e6, reason: 'event_apply', coherent: true, verification: 'unchecked', ...over,
})
const CHECKED = {
  verification: 'verified',
  live: false,
  state: 'as before',
  changed: 0,
  now: { tracks: 1204, playlists: 31, events: 12 },
  then: { tracks: 1198, playlists: 31, events: 11 },
}
const modalOf = (wrapper: Shown) => wrapper.get('.modal')
const confirm = (wrapper: Shown) => wrapper.find('.modal .btn-play')
async function review(routes: Parameters<typeof stubEngine>[0] = {}) {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
  const shown = await open('backups', {
    'GET /api/doctor/backups': { folder: '/Music/_syncbox/backups', backups: [backup()] },
    [`GET /api/doctor/backups/${GOOD}/check`]: CHECKED,
    [`POST /api/doctor/backups/${GOOD}/restore`]: {},
    ...routes,
  })
  await press(shown.wrapper, 'Go back…')
  return shown
}
async function agree(wrapper: Shown) {
  await vi.advanceTimersByTimeAsync(500)
  await confirm(wrapper).trigger('click')
  await flushPromises()
}

test('backups: what each one came before, how much they take, and what is proven', async () => {
  const backups = [
    backup(),
    backup({ name: 'rekordbox-db-20260703-090000', verification: 'verified' }),
    backup({ name: 'rekordbox-db-20260702-090000', verification: 'invalid' }),
    backup({ name: 'rekordbox-db-20260701-090000', reason: null, coherent: false, verification: 'unchecked' }),
  ]
  const { wrapper, calls } = await open('backups', { 'GET /api/doctor/backups': { folder: '/b', backups } })
  expect(wrapper.text()).toContain('4 backups, 244 MB')
  const rows = wrapper.findAll('.form li')
  expect(rows[0].text()).toContain('Sunday, October 18')
  expect(rows[0].text()).toContain('Before applying an event')
  // a file that is there is not a proof, and what has none offers no way back
  expect(rows.map((row) => row.get('span:nth-child(3)').text())).toEqual([
    'Not verified', 'Verified', 'Damaged', 'No proof',
  ])
  expect(rows.map((row) => row.find('button').exists())).toEqual([true, true, false, false])
  expect(wrapper.get('#retention-help').text()).toContain('48 hours, 30 days, 12 weeks and 12 months that had backups')

  const kept = wrapper.get<HTMLInputElement>('#retention')
  await kept.setValue('0')
  expect(asked(calls, 'PUT', '/api/settings').at(-1)!.body).toEqual({ backup_retention: 0 })
  await flushPromises()
  for (const wrong of ['', '-3', '2.5']) {
    await kept.setValue(wrong)
    await flushPromises()
    expect(kept.element.value).toBe('0') // it never shows what does not hold
  }
  expect(asked(calls, 'PUT', '/api/settings')).toHaveLength(1)
})

test('an unplugged drive is not "no backup", and its return shows them again', async () => {
  let there = false
  const { wrapper } = await open('backups', {
    'GET /api/doctor/backups': () => (there ? { folder: '/b', backups: [backup()] } : refuse(409, 'storage_unavailable')),
  })
  expect(wrapper.text()).toContain('plug its disk back in')
  expect(wrapper.text()).not.toContain('No backup yet')
  useStatusStore().unavailablePaths = ['storage_root']
  await flushPromises()
  there = true
  useStatusStore().unavailablePaths = []
  await flushPromises()
  expect(wrapper.text()).toContain('1 backup')
  expect(wrapper.text()).not.toContain('plug its disk back in')
})

test('going back reads the copy in full, says what changes, then asks', async () => {
  const { wrapper, calls } = await review()
  const text = modalOf(wrapper).text()
  expect(text).toContain('Backup verified.')
  expect(wrapper.findAll('.modal tbody tr').map((row) => row.text())).toEqual([
    'Tracks in Rekordbox12041198', 'Playlists in Rekordbox3131', 'Events1211',
  ])
  expect(text).toContain('The present state is saved first')

  // the second click of a double click, then Rekordbox open: nothing leaves
  await confirm(wrapper).trigger('click')
  await vi.advanceTimersByTimeAsync(500)
  useStatusStore().rbOpen = true
  await flushPromises()
  expect(confirm(wrapper).attributes('disabled')).toBeDefined()
  expect(calls.some((call) => call.path.endsWith('/restore'))).toBe(false)
  useStatusStore().rbOpen = false
  await flushPromises()
  await agree(wrapper)
  expect(calls.filter((call) => call.path.endsWith('/restore'))).toHaveLength(1)
  expect(wrapper.find('.modal').exists()).toBe(false)
  expect(wrapper.get('.notice').text()).toContain('Rekordbox and Syncbox are back to Sunday, October 18')
})

test.each([
  ['invalid', 'damaged or incomplete'],
  ['newer', 'a more recent Syncbox'],
])('a copy found %s has no button to go back to it', async (verification, words) => {
  const { wrapper } = await review({ [`GET /api/doctor/backups/${GOOD}/check`]: { verification } })
  expect(modalOf(wrapper).text()).toContain(words)
  expect(confirm(wrapper).exists()).toBe(false)
})

test('the answer to a restore is lost: nothing is claimed until it is checked', async () => {
  let live = false
  const { wrapper, calls } = await review({
    [`GET /api/doctor/backups/${GOOD}/check`]: () => ({ ...CHECKED, live }),
    [`POST /api/doctor/backups/${GOOD}/restore`]: () => {
      throw new TypeError('Failed to fetch')
    },
  })
  await agree(wrapper)
  expect(modalOf(wrapper).text()).toContain('does not know whether it went back')
  expect(confirm(wrapper).exists()).toBe(false)
  expect(usePlaceStore().collectionRevision).toBe(0)
  // it did not happen: said, and it can be asked again
  await press(wrapper, 'Check now')
  expect(modalOf(wrapper).text()).toContain('Nothing was changed: Syncbox did not go back.')
  expect(usePlaceStore().collectionRevision).toBe(0)
  await agree(wrapper)
  live = true
  await press(wrapper, 'Check now')
  expect(wrapper.get('.notice').text()).toContain('are back to')
  expect(usePlaceStore().collectionRevision).toBe(1)
  expect(calls.filter((call) => call.path.endsWith('/restore'))).toHaveLength(2)
})

test('Rekordbox was in that state already: a lost answer cannot be told', async () => {
  const { wrapper } = await review({
    [`GET /api/doctor/backups/${GOOD}/check`]: { ...CHECKED, live: true },
    [`POST /api/doctor/backups/${GOOD}/restore`]: () => {
      throw new TypeError('Failed to fetch')
    },
  })
  expect(modalOf(wrapper).text()).toContain('already in this state')
  await agree(wrapper)
  expect(modalOf(wrapper).text()).toContain('cannot tell whether it went back')
  expect(button(wrapper, 'Check now')).toBeUndefined()
})

test('settings that cannot be read are never replaced by the usual places', async () => {
  let down = true
  const calls = stubEngine({
    'GET /api/settings': () => (down ? refuse(500, 'internal_error') : STORED),
    'PUT /api/settings': (body) => ({ ...STORED, ...body }),
  })
  const wrapper = await show(SettingsScreen, { section: 'folders' })
  expect(wrapper.find('#storage_root').exists()).toBe(false)
  expect(asked(calls, 'PUT', '/api/settings')).toHaveLength(0)
  down = false
  await press(wrapper, 'Try again')
  expect(wrapper.get<HTMLInputElement>('#storage_root').element.value).toBe('/gone/away')
})

test('another music folder: what stays in the first one is said; an empty field changes nothing', async () => {
  const { wrapper, calls } = await open('folders')
  const music = wrapper.get<HTMLInputElement>('#storage_root')
  await music.setValue('/new')
  await flushPromises()
  expect(wrapper.get('#storage_root-help').text()).toContain('stay in /gone/away')
  const sent = asked(calls, 'PUT', '/api/settings').length
  await music.setValue('')
  await flushPromises()
  expect(music.element.value).toBe('/new')
  expect(asked(calls, 'PUT', '/api/settings').slice(sent).map((call) => call.body)).toEqual([{ storage_root: '/new' }])
})

test('everything is replaced only after it was compared, and the way back is told', async () => {
  vi.stubGlobal('__TAURI_INTERNALS__', {})
  picked.path = '/other/syncbox-data.db'
  let wrong = true
  const { wrapper, calls } = await open('general', {
    'POST /api/data/inspect': () =>
      wrong ? refuse(400, 'invalid_request', { message: 'data_file_unreadable' })
            : { now: { events: 12, sources: 4 }, then: { events: 3, sources: 4 }, sha256: 'a'.repeat(64) },
    'POST /api/data/import': { backup: '/app/syncbox.db.pre-import-1' },
  })
  await press(wrapper, 'Import…')
  expect(wrapper.get('.notice').text()).toContain('not a complete export of Syncbox')
  expect(wrapper.find('.modal').exists()).toBe(false)
  wrong = false
  await press(wrapper, 'Import…')
  expect(wrapper.findAll('.modal tbody tr').map((row) => row.text())).toEqual(['Events123', 'Followed playlists44'])
  expect(asked(calls, 'POST', '/api/data/import')).toHaveLength(0)
  await press(wrapper, 'Replace everything')
  expect(asked(calls, 'POST', '/api/data/import')[0].body).toEqual({ path: picked.path, sha256: 'a'.repeat(64) })
  expect(usePlaceStore().collectionRevision).toBe(1)
  expect(wrapper.get('.notice').text()).toContain('Your earlier data is kept in a file')
  expect(button(wrapper, 'Show the file')).toBeDefined()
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

const LOST = () => {
  throw new TypeError('Failed to fetch')
}

test('someone wrote to Rekordbox before the check: nobody can say how a lost restore ended', async () => {
  let state = 'as before'
  const { wrapper } = await review({
    [`GET /api/doctor/backups/${GOOD}/check`]: () => ({ ...CHECKED, state }),
    [`POST /api/doctor/backups/${GOOD}/restore`]: LOST,
  })
  await agree(wrapper)
  state = 'something else'
  await press(wrapper, 'Check now')
  expect(modalOf(wrapper).get('[role="alert"]').text()).toBe(i18n.global.t('restore.lost.unknown'))
  expect(modalOf(wrapper).text()).not.toContain('Nothing was changed')
  expect(confirm(wrapper).exists()).toBe(false)
})

test('a check that fails after a lost answer claims nothing, and can be asked again', async () => {
  let away = false
  const { wrapper } = await review({
    [`GET /api/doctor/backups/${GOOD}/check`]: () => (away ? refuse(409, 'backup_unreadable') : CHECKED),
    [`POST /api/doctor/backups/${GOOD}/restore`]: LOST,
  })
  await agree(wrapper)
  away = true
  await press(wrapper, 'Check now')
  expect(modalOf(wrapper).text()).toContain('This says nothing of the backup')
  expect(modalOf(wrapper).text()).toContain('does not know whether it went back')
  away = false
  await press(wrapper, 'Check now')
  expect(modalOf(wrapper).text()).toContain('Nothing was changed: Syncbox did not go back.')
  // the button that goes back is where "Check now" was: no double click reaches it
  await confirm(wrapper).trigger('click')
  await flushPromises()
  expect(modalOf(wrapper).text()).toContain('Nothing was changed')
})

test('a restore refused by the engine says why, and stays open', async () => {
  const { wrapper } = await review({
    [`POST /api/doctor/backups/${GOOD}/restore`]: () => refuse(409, 'acquisition_active'),
  })
  await agree(wrapper)
  expect(modalOf(wrapper).get('.field-error').text()).toBe(i18n.global.t('errors.acquisition_active'))
  expect(confirm(wrapper).attributes('disabled')).toBeUndefined()
})

test('how many tracks would change, down to one or none, in both languages', async () => {
  for (const [language, changed, words] of [
    ['en', 0, 'Every track of Rekordbox is still the same.'],
    ['en', 1, '1 track is not the same'],
    ['fr', 0, 'Tous les titres de Rekordbox sont restés les mêmes.'],
    ['fr', 1, '1 titre n’est pas le même'],
    ['fr', 106, '106 titres ne sont pas les mêmes'],
  ] as const) {
    i18n.global.locale.value = 'en'
    const { wrapper } = await review({ [`GET /api/doctor/backups/${GOOD}/check`]: { ...CHECKED, changed } })
    i18n.global.locale.value = language
    await flushPromises()
    expect(modalOf(wrapper).text(), `${language} ${changed}`).toContain(words)
    wrapper.unmount()
    vi.useRealTimers()
  }
})

test('what was done is still told when the list of backups cannot be read after it', async () => {
  let back = false
  const { wrapper } = await review({
    'GET /api/doctor/backups': () => (back ? refuse(409, 'storage_unavailable') : { folder: '/b', backups: [backup()] }),
    [`POST /api/doctor/backups/${GOOD}/restore`]: () => ((back = true), {}),
  })
  await agree(wrapper)
  expect(wrapper.get('.notice').text()).toContain('Rekordbox and Syncbox are back to')
  expect(wrapper.get('.field-error').text()).toBe(i18n.global.t('settings.backupsAway'))
  expect(wrapper.text()).not.toContain('Nothing was written')
})

test('two backups of the same minute are told apart, on screen and by a screen reader', async () => {
  const names = [GOOD, 'rekordbox-db-20261018-213042', 'rekordbox-db-20250703-090000']
  const { wrapper } = await open('backups', {
    'GET /api/doctor/backups': { folder: '/b', backups: names.map((name) => backup({ name })) },
  })
  const days = wrapper.findAll('.form li span:first-child').map((one) => one.text())
  expect(days[0]).toContain('9:30:00')
  expect(days[1]).toContain('9:30:42')
  expect(days[2]).toContain('2025')
  expect(new Set(wrapper.findAll('.form li button').map((one) => one.attributes('aria-label'))).size).toBe(3)
})

const HELD = { now: { events: 12 }, then: { events: 3 }, sha256: 'a'.repeat(64) }
async function replace(routes: Parameters<typeof stubEngine>[0]) {
  vi.stubGlobal('__TAURI_INTERNALS__', {})
  picked.path = '/other/syncbox-data.db'
  const shown = await open('general', { 'POST /api/data/inspect': HELD, ...routes })
  await press(shown.wrapper, 'Import…')
  await press(shown.wrapper, 'Replace everything')
  return shown
}

test('a replaced export needs a fresh comparison and confirmation', async () => {
  let sha256 = HELD.sha256
  const { wrapper, calls } = await replace({
    'POST /api/data/inspect': () => ({ ...HELD, sha256 }),
    'POST /api/data/import': () => refuse(409, 'stale_snapshot'),
  })
  expect(wrapper.get('.notice').text()).toContain(i18n.global.t('plan.stale'))
  expect(wrapper.find('.modal').exists()).toBe(false)
  sha256 = 'b'.repeat(64)
  await press(wrapper, 'Import…')
  expect(asked(calls, 'POST', '/api/data/import')).toHaveLength(1)
  await press(wrapper, 'Replace everything')
  expect(asked(calls, 'POST', '/api/data/import').map(({ body }) => body.sha256)).toEqual([HELD.sha256, sha256])
})

test('an import whose answer is lost claims nothing, and the settings are read again', async () => {
  const { wrapper, calls } = await replace({ 'POST /api/data/import': LOST })
  expect(wrapper.get('.notice').text()).toContain(i18n.global.t('settings.importLost'))
  expect(calls.map((call) => call.path).lastIndexOf('/api/settings'))
    .toBeGreaterThan(calls.map((call) => call.path).indexOf('/api/data/import'))
})

test('an import that worked is not called a failure because the settings cannot be read', async () => {
  let done = false
  const { wrapper } = await replace({
    'GET /api/settings': () => (done ? refuse(500, 'internal_error') : STORED),
    'POST /api/data/import': () => ((done = true), { backup: '/app/syncbox.db.pre-import-1' }),
  })
  expect(wrapper.get('.notice').attributes('data-tone')).toBe('success')
  expect(wrapper.get('.notice').text()).toContain('Your earlier data is kept in a file')
})

test('while macOS asks for access, the wait is explained', async () => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
  vi.stubGlobal('__TAURI_INTERNALS__', {})
  picked.path = '/other/out.db'
  let answer = () => {}
  const { wrapper } = await open('general', {
    'POST /api/data/export': () => new Promise((resolve) => (answer = () => resolve({}))),
  })
  await press(wrapper, 'Export…')
  expect(wrapper.text()).not.toContain(i18n.global.t('settings.waiting'))
  await vi.advanceTimersByTimeAsync(1000)
  expect(wrapper.text()).toContain(i18n.global.t('settings.waiting'))
  answer()
  await flushPromises()
  expect(wrapper.text()).not.toContain(i18n.global.t('settings.waiting'))
})

test('the first launch finds Rekordbox at its usual place, or asks', async () => {
  const fresh = { ...STORED, rekordbox_db_path: '', storage_root: '' }
  for (const there of [true, false]) {
    let stored: object = fresh
    const { wrapper, calls } = await open('folders', {
      'GET /api/settings': () => stored,
      'PUT /api/settings': (body) => (there ? (stored = { ...stored, ...body }) : refuse(400, 'invalid_request', { message: 'x' })),
    })
    expect(asked(calls, 'PUT', '/api/settings').map((call) => call.body))
      .toEqual([{ rekordbox_db_path: '~/Library/Pioneer/rekordbox/master.db' }])
    const field = wrapper.get<HTMLInputElement>('#rekordbox_db_path')
    expect(field.element.value).toBe(there ? '~/Library/Pioneer/rekordbox/master.db' : '')
    // nobody typed it: an empty field, not an error
    expect(wrapper.find('.field-error').exists()).toBe(false)
    expect(wrapper.text().includes('Found.')).toBe(there)
    wrapper.unmount()
  }
})

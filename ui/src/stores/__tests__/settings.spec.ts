import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'

import { i18n } from '../../i18n'
import { useSettingsStore } from '../settings'

const STORED = {
  spotify_client_id: '',
  rekordbox_db_path: '/rb/master.db',
  storage_root: '/music',
  backup_retention: 20,
  language: '',
}

beforeEach(() => setActivePinia(createPinia()))
afterEach(() => {
  vi.unstubAllGlobals()
  i18n.global.locale.value = 'en'
})

test('the first run opens the setup, in the language of the system', async () => {
  vi.stubGlobal('fetch', async () => Response.json({ ...STORED, storage_root: '' }))
  i18n.global.locale.value = 'fr' // what the system asked for, before the engine answers

  const settings = useSettingsStore()
  await settings.load()

  expect(settings.setupOpen).toBe(true)
  expect(i18n.global.locale.value).toBe('fr') // no language stored: nothing to impose
})

test('a stored language wins over the one of the system', async () => {
  vi.stubGlobal('fetch', async () => Response.json({ ...STORED, language: 'fr' }))
  await useSettingsStore().load()
  expect(i18n.global.locale.value).toBe('fr')
  expect(document.documentElement.lang).toBe('fr')
})

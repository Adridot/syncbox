/* The settings, as stored by the engine. `language` drives the locale of the
   whole interface; nothing works until both folders are `configured`. */

import { defineStore } from 'pinia'

import { api } from '../api/client'
import { i18n } from '../i18n'

export interface SettingsPayload {
  spotify_client_id: string
  rekordbox_db_path: string
  storage_root: string
  backup_retention: number
  language: string
  deezer_acquisition_enabled: boolean
  web_audio_enabled: boolean
}

function applyLocale(language: string): void {
  if (language === 'en' || language === 'fr') {
    i18n.global.locale.value = language
    document.documentElement.lang = language
    try {
      localStorage.setItem('syncbox.locale', language)
    } catch {
      /* cache only */
    }
  }
}

export const useSettingsStore = defineStore('settings', {
  state: () => ({
    values: null as SettingsPayload | null,
    loaded: false,
    /** the first-run setup, open until the user closes it */
    setupOpen: false,
  }),
  getters: {
    configured: (state) =>
      Boolean(state.values?.rekordbox_db_path && state.values?.storage_root),
  },
  actions: {
    async load() {
      this.values = await api.get<SettingsPayload>('/api/settings')
      if (!this.loaded) this.setupOpen = !this.configured
      this.loaded = true
      applyLocale(this.values.language)
    },
    /** Applied at once: it must work even before the engine answers. */
    async setLanguage(language: string) {
      applyLocale(language)
      await this.update({ language }).catch(() => {})
    },
    async update(partial: Partial<SettingsPayload>) {
      this.values = await api.put<SettingsPayload>('/api/settings', partial)
      applyLocale(this.values.language)
      return this.values
    },
  },
})

import { createI18n } from 'vue-i18n'

import { en } from './en'
import { fr } from './fr'

// The language picked in the settings is the truth. localStorage keeps it for
// the next start, before the settings are read. Nothing picked: the system's.
const picked = typeof localStorage === 'undefined' ? null : localStorage.getItem('syncbox.locale')
const system = navigator.language.startsWith('fr') ? 'fr' : 'en'

export const i18n = createI18n({
  legacy: false,
  locale: picked === 'en' || picked === 'fr' ? picked : system,
  fallbackLocale: 'en',
  messages: { en, fr },
  // French says "0 titre", English "0 tracks"
  pluralRules: { fr: (n: number) => (n > 1 ? 1 : 0) },
})
document.documentElement.lang = i18n.global.locale.value

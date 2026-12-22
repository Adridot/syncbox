<script setup lang="ts">
import { useI18n } from 'vue-i18n'

import { useSettingsStore } from '../stores/settings'

const { t } = useI18n()
const settings = useSettingsStore()
</script>

<template>
  <select
    :value="$i18n.locale"
    :aria-label="t('settings.language')"
    @change="settings.setLanguage(($event.target as HTMLSelectElement).value)"
  >
    <option value="fr">Français</option>
    <option value="en">English</option>
  </select>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

import FolderFields from '../components/FolderFields.vue'
import { SETTINGS_SECTIONS, type SettingsSection } from '../router'
import BackupsSettings from './settings/BackupsSettings.vue'
import GeneralSettings from './settings/GeneralSettings.vue'
import ServicesSettings from './settings/ServicesSettings.vue'

/** an empty string when the address names no section */
const props = defineProps<{ section?: SettingsSection | '' }>()
const { t } = useI18n()

const SECTIONS = {
  accounts: ServicesSettings,
  folders: FolderFields,
  backups: BackupsSettings,
  general: GeneralSettings,
}
const open = computed(() => props.section || 'accounts')
const version = __APP_VERSION__
</script>

<template>
  <div class="split">
    <nav class="split-list" :aria-label="t('nav.settings')">
      <ul class="split-items">
        <li v-for="name in SETTINGS_SECTIONS" :key="name">
          <router-link
            class="split-item name"
            :to="`/settings/${name}`"
            :aria-current="name === open ? 'page' : undefined"
          >
            {{ t(`settings.section.${name}`) }}
          </router-link>
        </li>
      </ul>
      <p class="split-foot dim">Syncbox {{ version }}</p>
    </nav>
    <section class="split-detail" :aria-label="t(`settings.section.${open}`)">
      <header class="detail-head">
        <h1>{{ t(`settings.section.${open}`) }}</h1>
      </header>
      <div class="detail-scroll">
        <div class="form">
          <component :is="SECTIONS[open]" />
        </div>
      </div>
    </section>
  </div>
</template>

<style scoped>
.split-items {
  padding-top: 12px;
}
.form {
  display: flex;
  flex-direction: column;
  gap: 16px;
  max-width: 640px;
}
.form :deep(h2:not(:first-child)) {
  margin-top: 14px;
}
.form :deep(.line) {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}
</style>

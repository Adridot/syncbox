<script setup lang="ts">
// First run: what Syncbox cannot guess, on one page. All of it stays in the
// settings, so nothing has to be done now.
import { useI18n } from 'vue-i18n'

import { useSettingsStore } from '../stores/settings'
import FolderFields from './FolderFields.vue'
import LanguageSelect from './LanguageSelect.vue'
import SpotifyAccount from './SpotifyAccount.vue'

const { t } = useI18n()
const settings = useSettingsStore()
</script>

<template>
  <div class="setup" role="dialog" aria-modal="true" :aria-label="t('setup.title')">
    <div class="drag" data-tauri-drag-region />
    <div class="page">
      <header>
        <img src="../assets/logo.png" alt="" width="40" height="40" />
        <h1>{{ t('setup.title') }}</h1>
        <LanguageSelect />
      </header>
      <p class="soft">{{ t('setup.lead') }}</p>
      <h2>{{ t('setup.folders') }}</h2>
      <FolderFields />
      <h2>{{ t('setup.spotify') }}</h2>
      <p class="soft">{{ t('setup.spotifyLead') }}</p>
      <SpotifyAccount />
      <footer>
        <button class="btn-primary" @click="settings.setupOpen = false">
          {{ t(settings.configured ? 'setup.start' : 'setup.later') }}
        </button>
      </footer>
    </div>
  </div>
</template>

<style scoped>
.setup {
  position: fixed;
  inset: 0;
  z-index: 50;
  background: var(--bg-base);
  overflow-y: auto;
}
.drag {
  height: var(--top-chrome-height);
}
.page {
  display: flex;
  flex-direction: column;
  gap: 16px;
  max-width: 600px;
  margin: 0 auto;
  padding: 12px 24px 40px;
}
header {
  display: flex;
  align-items: center;
  gap: 12px;
}
h1 {
  flex: 1;
}
h2 {
  margin-top: 14px;
}
footer {
  margin-top: 10px;
}
</style>

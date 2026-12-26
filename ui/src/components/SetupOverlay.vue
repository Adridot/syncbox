<script setup lang="ts">
// First run: both folders can also be chosen later in Settings.
import { useI18n } from 'vue-i18n'

import { useSettingsStore } from '../stores/settings'
import { useStatusStore } from '../stores/status'
import FolderFields from './FolderFields.vue'
import Icon from './Icon.vue'
import LanguageSelect from './LanguageSelect.vue'
import Logo from './Logo.vue'
import SpotifyAccount from './SpotifyAccount.vue'

const { t } = useI18n()
const settings = useSettingsStore()
const status = useStatusStore()
</script>

<template>
  <div class="setup" role="dialog" aria-modal="true" :aria-label="t('setup.title')">
    <div class="drag" data-tauri-drag-region />
    <div class="page">
      <header>
        <Logo width="44" height="44" />
        <h1>{{ t('setup.title') }}</h1>
        <LanguageSelect />
      </header>
      <p class="soft">{{ t('setup.lead') }}</p>
      <div class="scroll">
        <section>
          <h2>{{ t('setup.folders') }}</h2>
          <FolderFields />
        </section>
        <details class="spotify">
          <summary>
            <span>
              <strong>{{ t('setup.spotify') }}</strong>
              <span v-if="status.spotifyConnected" class="play">{{ t('spotifyAccount.connected') }}</span>
              <span v-else class="dim">{{ t('setup.spotifyLead') }}</span>
            </span>
            <Icon name="chevron" />
          </summary>
          <SpotifyAccount compact />
        </details>
      </div>
      <footer>
        <button class="btn-primary" @click="settings.setupOpen = false">
          {{ t(settings.configured ? 'setup.start' : 'setup.later') }}
          <Icon name="forward" />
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
  display: flex;
  flex-direction: column;
  align-items: center;
  background: var(--bg-base);
}
.drag {
  width: 100%;
  height: var(--top-chrome-height);
  flex: none;
}
.page {
  display: flex;
  flex-direction: column;
  min-height: 0;
  height: min(100%, 550px);
  width: min(100%, 656px);
  margin: auto 0;
  padding: 8px 0 24px;
}
header, footer, summary {
  display: flex;
  align-items: center;
  gap: 14px;
}
header, footer {
  flex: none;
  margin: 0 24px;
}
h1 {
  flex: 1;
  font-size: 26px;
  letter-spacing: -0.035em;
}
.page > p {
  margin: 10px 24px 12px;
}
.scroll {
  flex: 1;
  overflow-y: auto;
  overscroll-behavior: contain;
  padding: 0 24px;
}
section {
  display: grid;
  gap: 14px;
  margin: 12px 0 20px;
}
.spotify {
  border-top: 1px solid var(--line);
}
summary {
  justify-content: space-between;
  padding: 16px 0;
  cursor: pointer;
  text-wrap: pretty;
}
summary::-webkit-details-marker {
  display: none;
}
summary strong {
  display: block;
  margin-bottom: 3px;
  font-size: var(--size-large);
  font-weight: 600;
}
summary .icon {
  transform: rotate(-90deg);
  transition: transform var(--motion) ease-out;
}
summary:hover .icon {
  color: var(--play);
}
.spotify[open] {
  padding-bottom: 16px;
}
.spotify[open] .icon {
  transform: none;
}
footer {
  justify-content: flex-end;
  padding-top: 16px;
  border-top: 1px solid var(--line);
}
footer button {
  min-height: 36px;
  padding: 0 16px;
  gap: 12px;
}
</style>

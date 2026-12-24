<script setup lang="ts">
// The title bar is the navigation: four places and the settings, so the whole
// window below belongs to the music. It is also the one spot that says what
// the app is doing, or what it is waiting for.
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

import { useDownloadsStore } from '../stores/downloads'
import { useJobsStore } from '../stores/jobs'
import { useStatusStore } from '../stores/status'
import Icon from './Icon.vue'

const { t } = useI18n()
const status = useStatusStore()
const jobs = useJobsStore()
const downloads = useDownloadsStore()

const PLACES = ['events', 'performances', 'library', 'collection'] as const

const progress = computed(() => {
  const job = Object.values(jobs.active)[0]
  if (job) return { label: t(`jobs.${job.kind.replace('.', '_')}`), pct: job.pct }
  if (!downloads.running) return null
  const { done, total } = downloads
  return { label: t('jobs.downloads', { done, total }), pct: (100 * done) / total }
})
</script>

<template>
  <!-- "deep": the bar drags the window from anywhere but its controls -->
  <header class="titlebar" data-tauri-drag-region="deep">
    <span class="brand" aria-hidden="true">
      <!-- the bars of the app's own icon -->
      <svg viewBox="0 0 30 30" width="24" height="24">
        <path
          transform="skewX(-11) translate(4.5 0)"
          d="M2.6 11v8M7.6 6.5v17M12.6 2.5v25M17.6 8v14M22.6 4.5v21M27.6 10v10"
        />
      </svg>
      Syncbox
    </span>
    <nav class="places" :aria-label="t('nav.label')">
      <router-link v-for="place in PLACES" :key="place" class="place" :to="{ name: place }">
        <Icon :name="place" />{{ t(`nav.${place}`) }}
      </router-link>
    </nav>
    <div class="state" role="status">
      <template v-if="progress">
        <span class="cut">{{ progress.label }}</span>
        <progress max="100" :value="progress.pct || undefined" :aria-label="progress.label" />
      </template>
      <span v-else-if="status.rbOpen" class="waiting" :title="t('status.rekordboxOpenHelp')">
        {{ t('status.rekordboxOpen') }}
      </span>
      <router-link
        v-else-if="status.loaded && !status.spotifyConnected"
        class="link"
        to="/settings/accounts"
      >
        {{ t('status.connectSpotify') }}
      </router-link>
    </div>
    <router-link
      class="btn-icon"
      to="/settings"
      :aria-label="t('nav.settings')"
      :title="t('nav.settings')"
    >
      <Icon name="settings" />
    </router-link>
  </header>
</template>

<style scoped>
.titlebar {
  display: flex;
  align-items: center;
  gap: 16px;
  height: var(--top-chrome-height);
  padding: 0 12px 0 var(--traffic-light-clearance);
  border-bottom: 1px solid var(--line);
  background: var(--bg-raised);
}
.brand {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 16px;
  font-weight: 650;
  letter-spacing: -0.03em;
}
.brand svg {
  fill: none;
  stroke: var(--play);
  stroke-width: 3.2;
  stroke-linecap: round;
}
.places {
  display: flex;
  gap: 2px;
}
.place {
  display: flex;
  align-items: center;
  gap: 7px;
  padding: 6px 10px;
  border-radius: var(--radius);
  color: var(--text-soft);
  font-weight: 500;
  text-decoration: none;
}
.place:hover {
  color: var(--text);
}
.place.router-link-active,
.btn-icon.router-link-active {
  background: var(--bg-high);
  color: var(--text);
}
.place.router-link-active .icon {
  color: var(--play);
}
.state {
  flex: 1;
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 10px;
  min-width: 0;
  color: var(--text-soft);
}
.waiting {
  display: flex;
  align-items: center;
  gap: 7px;
  color: var(--cue);
}
.waiting::before {
  content: '';
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: currentColor;
}
progress {
  appearance: none;
  width: 110px;
  height: 4px;
  flex: none;
  border: 0;
  border-radius: 2px;
  background: var(--bg-high);
  overflow: hidden;
}
progress::-webkit-progress-bar {
  background: var(--bg-high);
}
progress::-webkit-progress-value {
  background: var(--text);
  transition: width 0.2s;
}
</style>

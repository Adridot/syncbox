<script setup lang="ts">
import { onBeforeUnmount, onMounted, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRouter } from 'vue-router'

import BackendDownOverlay from './components/BackendDownOverlay.vue'
import ConsentHost from './components/ConsentHost.vue'
import SetupOverlay from './components/SetupOverlay.vue'
import TitleBar from './components/TitleBar.vue'
import { useDownloadsStore } from './stores/downloads'
import { useSettingsStore } from './stores/settings'
import { useStatusStore } from './stores/status'

const { t } = useI18n()
const status = useStatusStore()
const settings = useSettingsStore()
const downloads = useDownloadsStore()
const router = useRouter()

// as soon as the engine answers, however long it took to start
watch(
  () => status.loaded,
  async (ready) => {
    if (!ready) return
    await settings.load().catch(() => {}) // the folder page loads them again
    await downloads.resume()
  },
  { immediate: true },
)

// Mac conventions: ⌘1 to ⌘4 for the places, ⌘, for the settings
const SHORTCUTS: Record<string, string> = {
  '1': '/events',
  '2': '/performances',
  '3': '/library',
  '4': '/collection',
  ',': '/settings',
}
function onKeydown(event: KeyboardEvent) {
  const path = (event.metaKey || event.ctrlKey) && SHORTCUTS[event.key]
  // a dialog belongs to its screen: it is answered or closed first
  if (!path || document.querySelector('[aria-modal="true"]')) return
  event.preventDefault()
  void router.push(path)
}
onMounted(() => window.addEventListener('keydown', onKeydown))
onBeforeUnmount(() => window.removeEventListener('keydown', onKeydown))
</script>

<template>
  <div class="app">
    <TitleBar :inert="settings.setupOpen" />
    <main class="main" :inert="settings.setupOpen">
      <p v-if="status.recoveryPending" class="no-folders" role="alert">
        {{ t('errors.link_recovery_required') }}
        <router-link class="link" to="/settings/general">{{ t('status.diagnostics') }}</router-link>
      </p>
      <p v-if="settings.loaded && !settings.configured" class="no-folders" role="status">
        {{ t('status.notConfigured') }}
        <router-link class="link" to="/settings/folders">{{ t('status.chooseFolders') }}</router-link>
      </p>
      <p v-for="path in status.unavailablePaths" :key="path" class="no-folders" role="status">
        {{ t(`status.unavailable.${path}`) }}
        <router-link class="link" to="/settings/folders">{{ t('status.correctPath') }}</router-link>.
      </p>
      <!-- keep-alive: a screen reopens on its last state, then refreshes
           silently (useRefreshOnReturn) -->
      <router-view v-if="status.loaded" v-slot="{ Component }">
        <keep-alive>
          <component :is="Component" class="screen" />
        </keep-alive>
      </router-view>
      <BackendDownOverlay v-if="status.backendDown" />
      <!-- the engine takes a few seconds to start: no screen asks it before -->
      <p v-else-if="!status.loaded" class="empty" role="status">{{ t('status.starting') }}</p>
    </main>
    <ConsentHost />
    <SetupOverlay v-if="settings.setupOpen" />
  </div>
</template>

<style scoped>
.app {
  display: flex;
  flex-direction: column;
  height: 100vh;
}
.main {
  position: relative;
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
}
.screen {
  flex: 1;
  min-height: 0;
}
.no-folders {
  padding: 8px 20px;
  border-bottom: 1px solid var(--line);
  color: var(--cue);
}
</style>

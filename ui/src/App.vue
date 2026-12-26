<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRouter } from 'vue-router'

import BackendDownOverlay from './components/BackendDownOverlay.vue'
import ConsentHost from './components/ConsentHost.vue'
import NoticeBar from './components/NoticeBar.vue'
import RecoveryModal from './components/RecoveryModal.vue'
import SetupOverlay from './components/SetupOverlay.vue'
import TitleBar from './components/TitleBar.vue'
import { announcement } from './lib/announce'
import { useAudioPreview } from './lib/audioPreview'
import { useDownloadsStore } from './stores/downloads'
import { usePlaceStore } from './stores/place'
import { useSettingsStore } from './stores/settings'
import { useStatusStore } from './stores/status'

const { t } = useI18n()
const status = useStatusStore()
const settings = useSettingsStore()
const downloads = useDownloadsStore()
const place = usePlaceStore()
const router = useRouter()
const { current: preview, failed, progress, stop } = useAudioPreview()
watch([() => router.currentRoute.value.path, () => place.collectionRevision, () => place.spotifyLeft], stop)
onBeforeUnmount(stop)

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

/** How an interrupted write ended, until the user has read it. Never worded as
    a success: nothing was done just now. */
const outcome = computed(() => {
  const { recovery, recoveryPending, read } = status
  if (!recovery || recoveryPending || recovery.at === read) return null
  const what = t(`recovery.kind.${recovery.kind}`, { name: recovery.name, n: recovery.tracks }, recovery.tracks)
  return { tone: 'info' as const, text: `${what} · ${t(`recovery.${recovery.state}`, { kept: recovery.kept, left: recovery.left })}` }
})

// Mac conventions: ⌘1 to ⌘4 for the places, ⌘, for the settings
const SHORTCUTS: Record<string, string> = {
  '1': '/events',
  '2': '/performances',
  '3': '/library',
  '4': '/collection',
  ',': '/settings',
}
function onKeydown(event: KeyboardEvent) {
  // on a French keyboard a digit takes Shift: the key itself counts too
  const path =
    (event.metaKey || event.ctrlKey) && (SHORTCUTS[event.key] ?? SHORTCUTS[event.code.replace('Digit', '')])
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
    <p class="sr-only" role="status">{{ announcement }}</p>
    <TitleBar :inert="settings.setupOpen || status.backendDown" />
    <main class="main" :inert="settings.setupOpen">
      <p v-if="status.recoveryPending" class="no-folders" role="alert">
        <template v-if="status.recovery?.kind">
          {{ t(`recovery.kind.${status.recovery.kind}`, { name: status.recovery.name, n: status.recovery.tracks }, status.recovery.tracks) }} ·
        </template>
        {{ t('recovery.paused') }}
        <button class="link" @click="status.diagnosing = true">{{ t('recovery.open') }}</button>
      </p>
      <NoticeBar class="outcome" :notice="outcome" @close="status.acknowledge()" />
      <p v-if="settings.loaded && !settings.configured" class="no-folders" role="status">
        {{ t('status.notConfigured') }}
        <router-link class="link" to="/settings/folders">{{ t('status.chooseFolders') }}</router-link>
      </p>
      <p v-for="path in status.unavailablePaths" :key="path" class="no-folders" role="status">
        {{ t(`status.unavailable.${path}`) }}
        <router-link class="link" to="/settings/folders">{{ t('status.correctPath') }}</router-link>.
      </p>
      <!-- Ordinary navigation keeps each screen. A restore discards all the
           collection screens together and leaves the receipt in Settings. -->
      <router-view v-if="status.loaded" v-slot="{ Component, route }">
        <keep-alive :key="place.collectionRevision">
          <component v-if="route.name !== 'settings'" :is="Component" :key="route.name ?? undefined" class="screen" :inert="status.backendDown" />
        </keep-alive>
        <keep-alive>
          <component v-if="route.name === 'settings'" :is="Component" class="screen" :inert="status.backendDown" />
        </keep-alive>
      </router-view>
      <div v-if="preview" class="preview-bar">
        <span class="cut">{{ preview.title }}</span>
        <span v-if="failed" role="alert" class="cue">{{ t('preview.unavailable') }}</span>
        <template v-else>
          <span class="dim">{{ preview.target.local ? t('preview.local') : 'Deezer' }}</span>
          <progress :value="progress" max="1" :aria-label="preview.title" />
        </template>
        <button class="btn-quiet" @click="stop">{{ t(failed ? 'common.close' : 'preview.stop') }}</button>
      </div>
      <BackendDownOverlay v-if="status.backendDown" />
      <!-- the engine takes a few seconds to start: no screen asks it before -->
      <p v-else-if="!status.loaded" class="empty" role="status">{{ t('status.starting') }}</p>
    </main>
    <RecoveryModal v-if="status.diagnosing" />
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
.preview-bar {
  display: flex;
  align-items: center;
  gap: 14px;
  padding: 4px 16px;
  border-top: 1px solid var(--line);
  background: var(--bg-raised);
}
.preview-bar .cut {
  max-width: 50%;
  font-weight: 600;
}
.preview-bar progress {
  flex: 1;
  height: 5px;
  accent-color: var(--play);
}
.preview-bar button {
  margin-left: auto;
}
.outcome {
  margin-top: 10px;
}
.no-folders {
  padding: 8px 20px;
  border-bottom: 1px solid var(--line);
  color: var(--cue);
}
</style>

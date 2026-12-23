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
      <!-- keep-alive: a screen reopens on its last state, then refreshes
           silently (useRefreshOnReturn) -->
      <router-view v-if="status.loaded" v-slot="{ Component }">
        <keep-alive>
          <component :is="Component" class="screen" :inert="status.backendDown" />
        </keep-alive>
      </router-view>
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
.outcome {
  margin-top: 10px;
}
.no-folders {
  padding: 8px 20px;
  border-bottom: 1px solid var(--line);
  color: var(--cue);
}
</style>

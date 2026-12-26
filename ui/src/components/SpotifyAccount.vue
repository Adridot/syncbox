<script setup lang="ts">
// Connecting Spotify. Spotify asks each user to register the app once: the
// steps are spelled out, with the address to paste, to the character.
import { onUnmounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'

import { api } from '../api/client'
import { describeError } from '../lib/errors'
import { useSpotifyConnect } from '../lib/useSpotifyConnect'
import { openExternal } from '../shell'
import { usePlaceStore } from '../stores/place'
import { useSettingsStore } from '../stores/settings'
import { useStatusStore } from '../stores/status'
import ModalShell from './ModalShell.vue'

defineProps<{ compact?: boolean }>()

const REDIRECT_URI = 'http://127.0.0.1:8765/callback' // spotify.py REDIRECT_URI

const { t } = useI18n()
const settings = useSettingsStore()
const status = useStatusStore()
const { connecting, error, connect } = useSpotifyConnect()

const clientId = ref('')
watch(
  () => settings.values?.spotify_client_id,
  (stored) => (clientId.value = stored ?? ''),
  { immediate: true },
)
const copied = ref(false)
const copyFailed = ref(false)
let resetCopy: ReturnType<typeof setTimeout> | undefined
onUnmounted(() => clearTimeout(resetCopy))
const leaving = ref(false)

async function saveAndConnect() {
  error.value = null
  try {
    if (clientId.value.trim() !== settings.values?.spotify_client_id)
      await settings.update({ spotify_client_id: clientId.value.trim() })
    await connect()
  } catch (cause) {
    error.value = describeError(cause)
  }
}
async function disconnect() {
  leaving.value = false
  error.value = null
  try {
    const { playlists_kept: kept } = await api.delete<{ playlists_kept?: boolean }>('/api/spotify/session')
    usePlaceStore().forgetSpotify()
    await status.refresh()
    if (kept) error.value = t('spotifyAccount.kept')
  } catch (cause) {
    error.value = describeError(cause)
  }
}
async function copy() {
  clearTimeout(resetCopy)
  copied.value = copyFailed.value = false
  try {
    await navigator.clipboard.writeText(REDIRECT_URI)
    copied.value = true
    resetCopy = setTimeout(() => (copied.value = false), 2000)
  } catch {
    copyFailed.value = true
  }
}
</script>

<template>
  <p v-if="status.spotifyConnected">
    <span class="play">{{ t('spotifyAccount.connected') }}</span>
    <button class="btn-secondary" @click="leaving = true">
      {{ t('spotifyAccount.disconnect') }}
    </button>
  </p>
  <form v-else class="field" @submit.prevent="saveAndConnect">
    <label for="client-id">{{ t('spotifyAccount.clientId') }}</label>
    <div class="line">
      <input id="client-id" v-model="clientId" name="client-id" autocomplete="off" :spellcheck="false" />
      <button :class="compact ? 'btn-secondary' : 'btn-primary'" type="submit" :disabled="connecting || !clientId.trim()">
        {{ t(connecting ? 'spotifyAccount.connecting' : 'spotifyAccount.connect') }}
      </button>
    </div>
    <details :open="!compact && !settings.values?.spotify_client_id">
      <summary>{{ t('spotifyAccount.howTo') }}</summary>
      <ol>
        <li>
          <button
            type="button"
            class="link"
            @click="openExternal('https://developer.spotify.com/dashboard')"
          >
            {{ t('spotifyAccount.step1') }}
          </button>
        </li>
        <li>{{ t('spotifyAccount.step2') }}</li>
        <li>
          {{ t('spotifyAccount.step3') }}
          <span class="path">{{ REDIRECT_URI }}</span>
          <button type="button" class="btn-secondary" @click="copy">
            {{ t(copied ? 'spotifyAccount.copied' : 'spotifyAccount.copy') }}
          </button>
          <span v-if="copyFailed" role="alert" class="field-error">{{ t('spotifyAccount.copyFailed') }}</span>
        </li>
        <li>{{ t('spotifyAccount.step4') }}</li>
        <li>{{ t('spotifyAccount.step5') }}</li>
      </ol>
    </details>
  </form>
  <p v-if="error" class="field-error" role="alert">{{ error }}</p>
  <ModalShell v-if="leaving" :title="t('spotifyAccount.disconnectTitle')" @close="leaving = false">
    <p>{{ t('spotifyAccount.disconnectBody') }}</p>
    <template #foot>
      <button class="btn-secondary" @click="leaving = false">{{ t('common.cancel') }}</button>
      <button class="btn-danger" @click="disconnect">
        {{ t('spotifyAccount.disconnectConfirm') }}
      </button>
    </template>
  </ModalShell>
</template>

<style scoped>
.line {
  display: flex;
  gap: 8px;
}
.line input {
  flex: 1;
}
p {
  display: flex;
  align-items: center;
  gap: 12px;
}
summary {
  color: var(--text-soft);
  cursor: pointer;
}
ol {
  margin: 8px 0 0;
  padding-left: 20px;
  color: var(--text-soft);
}
li {
  padding: 3px 0;
}
.path {
  user-select: all;
  -webkit-user-select: all;
  display: inline-block;
  margin-right: 8px;
}
</style>

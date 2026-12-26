<script setup lang="ts">
// Where music is listed and where it can come from. Spotify is enough to start;
// the two download services are off until asked for, each with its own add-on.
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'

import { api } from '../../api/client'
import type { DownloadServices } from '../../api/types'
import SpotifyAccount from '../../components/SpotifyAccount.vue'
import { describeError, explain } from '../../lib/errors'
import { useRefreshOnReturn } from '../../lib/refresh'
import { formatSize } from '../../lib/tracks'
import { useSettingsStore } from '../../stores/settings'

const { t } = useI18n()
const settings = useSettingsStore()

const state = ref<DownloadServices | null>(null)
const session = ref('')
const busy = ref(false)
const installing = ref('')
const error = ref<{ id: string; text: string } | null>(null)
const loadError = ref('')

const services = computed(() =>
  state.value
    ? [
        {
          id: 'deezer',
          on: state.value.enabled,
          setting: 'deezer_acquisition_enabled',
          addOn: state.value.component,
          install: '/api/acquisition/component/install',
        },
        {
          id: 'web',
          on: state.value.web_audio.enabled,
          setting: 'web_audio_enabled',
          addOn: state.value.web_audio.component,
          install: '/api/acquisition/web-audio/install',
        },
      ]
    : [],
)

async function act(id: string, request: () => Promise<unknown> = async () => {}) {
  busy.value = true
  error.value = null
  try {
    await request()
  } catch (cause) {
    error.value = { id, text: describeError(cause) }
  }
  try {
    state.value = await api.get<DownloadServices>('/api/acquisition/deezer')
    loadError.value = ''
  } catch (cause) {
    loadError.value = describeError(cause)
  } finally {
    busy.value = false
  }
}
useRefreshOnReturn(() => act(''))

async function turn(id: string, setting: string, box: EventTarget | null) {
  const { checked } = box as HTMLInputElement
  await act(id, () => settings.update({ [setting]: checked }))
  // refused: the box goes back to what the engine holds
  ;(box as HTMLInputElement).checked = services.value.some((one) => one.id === id && one.on)
}
async function install(id: string, path: string) {
  installing.value = id
  await act(id, () => api.post(path))
  installing.value = ''
}
async function saveSession() {
  const arl = session.value.trim()
  session.value = '' // it never stays on screen, whatever happens next
  await act('deezer', () => api.put('/api/acquisition/deezer/arl', { arl }))
}
</script>

<template>
  <h2>Spotify</h2>
  <p class="soft">{{ t('settings.spotifyHelp') }}</p>
  <SpotifyAccount />

  <h2>{{ t('settings.downloads') }}</h2>
  <p class="soft">{{ t('settings.downloadsHelp') }}</p>
  <div v-if="loadError" class="line">
    <span role="alert" class="field-error">{{ loadError }}</span>
    <button class="btn-secondary" :disabled="busy" @click="act('')">{{ t('common.retry') }}</button>
  </div>
  <div v-for="{ id, on, setting, addOn, install: path } in services" :key="id" class="service">
    <label class="check">
      <input
        type="checkbox"
        :checked="on"
        :disabled="busy"
        @change="turn(id, setting, $event.target)"
      />
      {{ t(`settings.${id}`) }}
    </label>
    <template v-if="on">
      <p v-if="addOn.reason" class="field-error">{{ explain(addOn.reason) ?? addOn.reason }}</p>
      <p v-else-if="!addOn.installed" class="line">
        {{ t('settings.addOn', { size: formatSize(addOn.size) }) }}
        <button class="btn-secondary" :disabled="busy" @click="install(id, path)">
          {{ t(installing === id ? 'settings.installing' : 'settings.install') }}
        </button>
      </p>
      <p v-if="id === 'deezer' && state?.has_arl" class="line">
        <span class="play">{{ t('settings.sessionSaved') }}</span>
        <button
          class="btn-secondary"
          :disabled="busy"
          @click="act(id, () => api.delete('/api/acquisition/deezer/arl'))"
        >
          {{ t('settings.sessionForget') }}
        </button>
      </p>
      <form v-else-if="id === 'deezer'" class="field" @submit.prevent="saveSession">
        <label for="deezer-session">{{ t('settings.session') }}</label>
        <div class="line">
          <input
            id="deezer-session"
            v-model="session"
            type="password"
            autocomplete="off"
            aria-describedby="deezer-session-help"
          />
          <button class="btn-primary" type="submit" :disabled="busy || !session.trim()">
            {{ t('common.save') }}
          </button>
        </div>
        <span id="deezer-session-help" class="field-help">{{ t('settings.sessionHelp') }}</span>
      </form>
    </template>
    <p v-if="error?.id === id" class="field-error" role="alert">{{ error.text }}</p>
  </div>
</template>

<style scoped>
.service {
  display: flex;
  flex-direction: column;
  gap: 12px;
}
/* what a service needs lines up under its name, past the box */
.service > :not(.check) {
  margin-left: 24px;
}
input[type='password'] {
  flex: 1;
}
</style>

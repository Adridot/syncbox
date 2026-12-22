<script setup lang="ts">
// A name, and the playlist the client sent if there is one. The rest (links,
// files) is added in the event itself.
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'

import { api } from '../api/client'
import type { EventSummary } from '../api/types'
import { describeError } from '../lib/errors'
import { usePlaylistLink } from '../lib/playlistLink'
import { useStatusStore } from '../stores/status'
import ModalShell from './ModalShell.vue'

const emit = defineEmits<{ close: []; created: [event: EventSummary] }>()
const { t } = useI18n()
const status = useStatusStore()

const { link, playlistId, preview, checking, linkError } = usePlaylistLink()
const name = ref('')
const busy = ref(false)
const failure = ref('')
const error = computed(
  () =>
    failure.value ||
    linkError.value ||
    (link.value.trim() && !playlistId.value ? t('newEvent.notAPlaylist') : ''),
)
watch(preview, (found) => (name.value ||= found?.name ?? ''))

async function create() {
  busy.value = true
  failure.value = ''
  try {
    emit(
      'created',
      await api.post<EventSummary>('/api/events', {
        name: name.value.trim(),
        ...(playlistId.value ? { spotify_playlist_id: playlistId.value } : { manual: true }),
      }),
    )
  } catch (cause) {
    failure.value = describeError(cause)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <ModalShell :title="t('newEvent.title')" :busy="busy" @close="emit('close')">
    <form id="new-event" class="fields" @submit.prevent="create">
      <div class="field">
        <label for="event-link">{{ t('newEvent.link') }}</label>
        <input
          id="event-link"
          v-model="link"
          placeholder="https://open.spotify.com/playlist/…"
          autocomplete="off"
          :spellcheck="false"
        />
        <span class="field-help" role="status">
          <template v-if="checking">{{ t('common.loading') }}</template>
          <template v-else-if="preview">
            {{ t('newEvent.found', { name: preview.name, n: preview.tracks_total }) }}
          </template>
          <template v-else-if="!status.spotifyConnected && status.loaded">
            {{ t('newEvent.spotifyNeeded') }}
          </template>
          <template v-else>{{ t('newEvent.linkHelp') }}</template>
        </span>
      </div>
      <div class="field">
        <label for="event-name">{{ t('newEvent.name') }}</label>
        <input id="event-name" v-model="name" autocomplete="off" required />
        <span class="field-help">{{ t('newEvent.nameHelp') }}</span>
      </div>
      <p v-if="error" class="field-error" role="alert">{{ error }}</p>
    </form>
    <template #foot>
      <button class="btn-secondary" :disabled="busy" @click="emit('close')">{{ t('common.cancel') }}</button>
      <button
        class="btn-primary"
        type="submit"
        form="new-event"
        :disabled="busy || checking || !name.trim()"
      >
        {{ t(busy ? 'newEvent.creating' : 'newEvent.create') }}
      </button>
    </template>
  </ModalShell>
</template>

<style scoped>
.fields {
  display: flex;
  flex-direction: column;
  gap: 16px;
}
</style>

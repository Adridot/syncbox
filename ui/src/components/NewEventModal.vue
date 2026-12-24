<script setup lang="ts">
// A name, a day if it is known, and the playlist the client sent if there is
// one. The rest (links, files) is added in the event itself. The same dialog
// corrects the name and the day of an event that exists.
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'

import { api } from '../api/client'
import type { EventSummary } from '../api/types'
import { describeError } from '../lib/errors'
import { usePlaylistLink } from '../lib/playlistLink'
import { useStatusStore } from '../stores/status'
import ModalShell from './ModalShell.vue'

const props = defineProps<{ event?: EventSummary }>()
const emit = defineEmits<{ close: []; saved: [event: EventSummary] }>()
const { t } = useI18n()
const status = useStatusStore()

const { link, playlistId, preview, checking, linkError } = usePlaylistLink()
const name = ref(props.event?.name ?? '')
const day = ref(props.event?.held_on ?? '')
/** Rekordbox has a playlist and a tag of this name: it does not move any more. */
const locked =
  props.event !== undefined && (props.event.status !== 'pending' || !!props.event.applied_at)
const busy = ref(false)
const failure = ref('')
const linkIssue = computed(
  () => linkError.value || (link.value.trim() && !playlistId.value ? t('newEvent.notAPlaylist') : ''),
)
const canSave = computed(
  () =>
    !busy.value &&
    !!name.value.trim() &&
    !checking.value &&
    (!link.value.trim() || (!!playlistId.value && !!preview.value)),
)
watch([name, day, link], () => (failure.value = ''))
watch(preview, (found) => (name.value ||= found?.name ?? ''))

const create = () =>
  api.post<EventSummary>('/api/events', {
    name: name.value.trim(),
    ...(day.value && { held_on: day.value }),
    ...(playlistId.value ? { spotify_playlist_id: playlistId.value } : { manual: true }),
  })
const change = (event: EventSummary) =>
  api.patch<EventSummary>(`/api/events/${event.id}`, {
    ...(!locked && name.value.trim() !== event.name && { name: name.value.trim() }),
    held_on: day.value,
  })
async function save() {
  if (!canSave.value) return
  busy.value = true
  failure.value = ''
  try {
    emit('saved', await (props.event ? change(props.event) : create()))
  } catch (cause) {
    failure.value = describeError(cause)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <ModalShell
    :title="t(event ? 'newEvent.editTitle' : 'newEvent.title')"
    :busy="busy"
    @close="emit('close')"
  >
    <form id="new-event" class="fields" @submit.prevent="save">
      <div class="field">
        <label for="event-name">{{ t('newEvent.name') }}</label>
        <input
          id="event-name"
          v-model="name"
          autocomplete="off"
          required
          :readonly="locked"
          aria-describedby="event-name-help"
        />
        <span id="event-name-help" class="field-help">
          {{ t(locked ? 'newEvent.nameLocked' : 'newEvent.nameHelp') }}
        </span>
      </div>
      <div class="field">
        <label for="event-day">{{ t('newEvent.day') }}</label>
        <input
          id="event-day"
          v-model="day"
          class="day"
          :class="{ unset: !day }"
          type="date"
          aria-describedby="event-day-help"
        />
        <span id="event-day-help" class="field-help">{{ t('newEvent.dayHelp') }}</span>
      </div>
      <div v-if="!event" class="field">
        <label for="event-link">{{ t('newEvent.link') }}</label>
        <input
          id="event-link"
          v-model="link"
          placeholder="https://open.spotify.com/playlist/…"
          autocomplete="off"
          :spellcheck="false"
          :aria-invalid="!!linkIssue"
          aria-describedby="event-link-help"
        />
        <span v-if="linkIssue" id="event-link-help" class="field-error" role="alert">
          {{ linkIssue }}
        </span>
        <span v-else id="event-link-help" class="field-help" role="status">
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
      <p v-if="failure" class="field-error" role="alert">{{ failure }}</p>
    </form>
    <template #foot>
      <button class="btn-secondary" :disabled="busy" @click="emit('close')">{{ t('common.cancel') }}</button>
      <button
        class="btn-primary"
        type="submit"
        form="new-event"
        :disabled="!canSave"
      >
        {{ t(event ? 'common.save' : busy ? 'newEvent.creating' : 'newEvent.create') }}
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
.day {
  align-self: flex-start;
}
</style>

<script setup lang="ts">
// Tags of one or several followed tracks, as changes: what is not named here
// stays as it is (D16).
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'

import { api } from '../api/client'
import type { LibraryTrack, MyTag } from '../api/types'
import { describeError } from '../lib/errors'
import { trackName } from '../lib/tracks'
import ModalShell from './ModalShell.vue'
import TagPicker from './TagPicker.vue'

const props = defineProps<{ tracks: LibraryTrack[]; catalog: MyTag[] }>()
const emit = defineEmits<{ close: []; saved: [] }>()
const { t } = useI18n()

const add = ref<string[]>([])
const remove = ref<string[]>([])
const busy = ref(false)
const error = ref('')
const current = computed<MyTag[]>(() =>
  [...new Set(props.tracks.flatMap((track) => track.tags))].map((name) => ({ name, category: null })),
)
const title = computed(() =>
  props.tracks.length === 1
    ? t('tags.titleOne', { track: trackName(props.tracks[0]) })
    : t('tags.title', props.tracks.length),
)

async function save() {
  busy.value = true
  error.value = ''
  try {
    await api.post('/api/library/tracks/tags', {
      track_ids: props.tracks.map((track) => track.id),
      add: add.value,
      remove: remove.value,
    })
    emit('saved')
  } catch (cause) {
    error.value = describeError(cause)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <ModalShell :title="title" :busy="busy" @close="emit('close')">
    <div class="field">
      <span class="field-label">{{ t('tags.toAdd') }}</span>
      <TagPicker v-model="add" :catalog="catalog" :label="t('tags.add')" />
    </div>
    <div v-if="current.length" class="field">
      <span class="field-label">{{ t('tags.toRemove') }}</span>
      <TagPicker v-model="remove" :catalog="current" :label="t('tags.pick')" />
      <span class="field-help">{{ t('tags.removeHelp') }}</span>
    </div>
    <p v-if="error" class="field-error" role="alert">{{ error }}</p>
    <template #foot>
      <button class="btn-secondary" :disabled="busy" @click="emit('close')">{{ t('common.cancel') }}</button>
      <button class="btn-primary" :disabled="busy || !(add.length || remove.length)" @click="save">
        {{ t('common.save') }}
      </button>
    </template>
  </ModalShell>
</template>

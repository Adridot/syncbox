<script setup lang="ts">
// Last look before writing tags to Rekordbox: how many tracks get which tag.
// A playlist set to the wrong tag shows here, while nothing is written yet.
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'

import { api } from '../api/client'
import type { LibraryTrack } from '../api/types'
import { describeError } from '../lib/errors'
import { useStatusStore } from '../stores/status'
import ModalShell from './ModalShell.vue'

const props = defineProps<{ tracks: LibraryTrack[] }>()
const emit = defineEmits<{ close: []; applied: [imported: number, requested: number] }>()
const { t } = useI18n()
const status = useStatusStore()

const busy = ref(false)
const error = ref('')
const files = computed(() => props.tracks.filter((track) => track.status === 'ready').length)
const byTag = computed(() => {
  const tags = new Map<string, number>()
  for (const track of props.tracks)
    // a downloaded file is not in the collection yet: it gets all its tags
    for (const tag of track.status === 'ready' ? track.tags : track.missing_tags)
      tags.set(tag, (tags.get(tag) ?? 0) + 1)
  return [...tags].sort((a, b) => b[1] - a[1])
})

async function apply() {
  busy.value = true
  error.value = ''
  try {
    const track_ids = props.tracks.map((track) => track.id)
    const { imported } = await api.post<{ imported: number }>('/api/library/apply', {
      track_ids,
    })
    status.acknowledge()
    emit('applied', imported, track_ids.length)
  } catch (cause) {
    error.value = describeError(cause)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <ModalShell :title="t('library.applyTitle', tracks.length)" :busy="busy" @close="emit('close')">
    <p v-if="files">{{ t('library.applyFiles', files) }}</p>
    <ul>
      <li v-for="[tag, n] in byTag" :key="tag">
        {{ t('library.applyTag', { n, tag }, n) }}
      </li>
    </ul>
    <p>{{ t('apply.backup') }}</p>
    <p v-if="error" class="field-error" role="alert">{{ error }}</p>
    <template #foot>
      <button class="btn-secondary" :disabled="busy" @click="emit('close')">
        {{ t('common.cancel') }}
      </button>
      <button class="btn-play" :disabled="busy || status.rbOpen" @click="apply">
        {{ t(status.rbOpen ? 'status.closeToApply' : busy ? 'apply.busy' : 'apply.confirm') }}
      </button>
    </template>
  </ModalShell>
</template>

<style scoped>
ul {
  margin: 0;
  padding-left: 18px;
}
</style>

<script setup lang="ts">
// "I already have this one": the files Syncbox found that look like the track,
// or any other file of the computer.
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'

import { api } from '../api/client'
import type { MissingEntry } from '../api/types'
import { describeError } from '../lib/errors'
import { fileName, formatDuration, trackName } from '../lib/tracks'
import { pickFile } from '../shell'
import { useStatusStore } from '../stores/status'
import ModalShell from './ModalShell.vue'

const props = defineProps<{ entry: MissingEntry }>()
const emit = defineEmits<{ close: []; chosen: [] }>()
const { t } = useI18n()
const status = useStatusStore()

const found = props.entry.relink_candidates
const selected = ref<string | null>(found[0]?.path ?? null)
const other = ref<string | null>(null)
const busy = ref(false)
const error = ref('')

// a collection entry is changed in Rekordbox itself; the others are only
// remembered by Syncbox until the next apply
const blocked = computed(() => props.entry.scope === 'collection' && status.rbOpen)

async function browse() {
  const path = await pickFile()
  if (path) other.value = selected.value = path
}
async function confirm() {
  busy.value = true
  error.value = ''
  try {
    if (props.entry.scope === 'collection')
      await api.post(`/api/missing/collection/${props.entry.id}/relink`, { path: selected.value })
    else
      await api.post(`/api/missing/${props.entry.scope}/${props.entry.id}/status`, {
        status: 'relinked',
        path: selected.value,
      })
    emit('chosen')
  } catch (cause) {
    error.value = describeError(cause)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <ModalShell :title="t('useFile.title', { track: trackName(entry) })" :busy="busy" @close="emit('close')">
    <p v-if="!found.length && !other">{{ t('useFile.nothingFound') }}</p>
    <label v-for="file in found" :key="file.path" class="choice">
      <input v-model="selected" type="radio" name="file" :value="file.path" />
      <span>
        <b>{{ fileName(file.path) }}</b>
        {{ file.format.toUpperCase() }} {{ formatDuration((file.duration_s ?? 0) * 1000) }}
        <span class="path">{{ file.path }}</span>
      </span>
    </label>
    <label v-if="other" class="choice">
      <input v-model="selected" type="radio" name="file" :value="other" />
      <span
        ><b>{{ fileName(other) }}</b> <span class="path">{{ other }}</span></span
      >
    </label>
    <div>
      <button class="btn-secondary" @click="browse">{{ t('useFile.browse') }}</button>
    </div>
    <p v-if="error" class="field-error" role="alert">{{ error }}</p>
    <template #foot>
      <button class="btn-secondary" :disabled="busy" @click="emit('close')">{{ t('common.cancel') }}</button>
      <button class="btn-primary" :disabled="busy || blocked || !selected" @click="confirm">
        {{ blocked ? t('status.closeFirst') : t('useFile.confirm') }}
      </button>
    </template>
  </ModalShell>
</template>

<style scoped>
.path {
  display: block;
}
</style>

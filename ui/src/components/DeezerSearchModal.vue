<script setup lang="ts">
// Search by hand when the automatic lookup fails or picks the wrong edition.
// A 30 s preview lets the ear decide.
import { onMounted, onUnmounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'

import { api } from '../api/client'
import type { DeezerSearchResult } from '../api/types'
import { useAudioPreview } from '../lib/audioPreview'
import { describeError } from '../lib/errors'
import { formatDuration, trackName } from '../lib/tracks'
import ModalShell from './ModalShell.vue'
import PreviewSleeve from './PreviewSleeve.vue'

const props = defineProps<{
  track: { title: string | null; artist: string | null; duration_ms?: number | null }
}>()
const emit = defineEmits<{ close: []; pick: [deezerTrackId: number] }>()
const { t } = useI18n()
const { stop } = useAudioPreview()

const query = ref([props.track.artist, props.track.title].filter(Boolean).join(' '))
const results = ref<DeezerSearchResult[] | null>(null)
const busy = ref(false)
const error = ref('')

async function search() {
  const text = query.value.trim()
  if (busy.value || !text) return
  busy.value = true
  error.value = ''
  try {
    results.value = (
      await api.get<{ results: DeezerSearchResult[] }>(
        `/api/acquisition/deezer/search?q=${encodeURIComponent(text)}`,
      )
    ).results
  } catch (cause) {
    error.value = describeError(cause)
  } finally {
    busy.value = false
  }
}
onMounted(search)
onUnmounted(stop)
</script>

<template>
  <ModalShell :title="t('deezer.title')" width="620px" @close="emit('close')">
    <p v-if="track.duration_ms">
      {{ t('version.lead') }} <b>{{ trackName(track) }} {{ formatDuration(track.duration_ms) }}</b>
    </p>
    <form class="search" @submit.prevent="search">
      <input v-model="query" type="search" :aria-label="t('deezer.query')" :spellcheck="false" />
      <button class="btn-secondary" type="submit" :disabled="busy">{{ t('deezer.search') }}</button>
    </form>
    <p v-if="error" class="field-error" role="alert">{{ error }}</p>
    <p v-else-if="busy && !results">{{ t('common.loading') }}</p>
    <p v-else-if="results && !results.length">{{ t('deezer.empty') }}</p>
    <ul v-if="results?.length">
      <li v-for="result in results" :key="result.id">
        <PreviewSleeve :track="result" />
        <span class="cut">
          <b>{{ result.title }}</b><br />
          {{ result.artist }}<span v-if="result.album" class="dim">, {{ result.album }}</span>
        </span>
        <span class="length">{{ formatDuration((result.duration ?? 0) * 1000) }}</span>
        <button class="btn-secondary" @click="emit('pick', result.id)">
          {{ t('find.download') }}
        </button>
      </li>
    </ul>
    <template #foot>
      <button class="btn-secondary" @click="emit('close')">{{ t('common.close') }}</button>
    </template>
  </ModalShell>
</template>

<style scoped>
.search {
  display: flex;
  gap: 8px;
}
.search input {
  flex: 1;
}
ul {
  margin: 0;
  padding: 0;
  list-style: none;
}
li {
  display: grid;
  grid-template-columns: 40px minmax(0, 1fr) 48px auto;
  align-items: center;
  gap: 12px;
  padding: 6px 0;
}
b {
  color: var(--text);
}
.length {
  text-align: right;
}
li :deep(.sleeve) {
  width: 40px;
  height: 40px;
}
</style>

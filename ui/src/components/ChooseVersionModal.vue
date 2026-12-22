<script setup lang="ts">
// Several entries of the collection could be this track, or the wrong one was
// picked: the user decides, and the automatic matching never undoes it.
import { onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'

import { api } from '../api/client'
import type { MatchCandidate } from '../api/types'
import { describeError } from '../lib/errors'
import { formatDuration, trackName } from '../lib/tracks'
import ModalShell from './ModalShell.vue'

const props = defineProps<{
  track: {
    title: string | null
    artist: string | null
    duration_ms: number | null
    content_id: string | null
  }
  /** address of the track: /api/events/1/tracks/2 or /api/library/tracks/2 */
  path: string
}>()
const emit = defineEmits<{ close: []; chosen: [] }>()
const { t } = useI18n()

const candidates = ref<MatchCandidate[] | null>(null)
const selected = ref<string | null>(null)
const busy = ref(false)
const error = ref('')

onMounted(async () => {
  try {
    candidates.value = (
      await api.get<{ candidates: MatchCandidate[] }>(`${props.path}/candidates`)
    ).candidates
    selected.value = props.track.content_id ?? candidates.value[0]?.content_id ?? null
  } catch (cause) {
    error.value = describeError(cause)
  }
})

async function choose(contentId: string | null) {
  busy.value = true
  error.value = ''
  try {
    await api.post(`${props.path}/match`, { content_id: contentId })
    emit('chosen')
  } catch (cause) {
    error.value = describeError(cause)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <ModalShell :title="t('version.title')" :busy="busy" @close="emit('close')">
    <p>
      {{ t('version.lead') }}
      <b>{{ trackName(track) }} {{ formatDuration(track.duration_ms) }}</b>
    </p>
    <p v-if="!candidates && !error">{{ t('common.loading') }}</p>
    <p v-else-if="candidates && !candidates.length">{{ t('version.none') }}</p>
    <label v-for="candidate in candidates ?? []" :key="candidate.content_id" class="choice">
      <input v-model="selected" type="radio" name="version" :value="candidate.content_id" />
      <span>
        <b>{{ trackName(candidate) }}</b>
        {{ formatDuration(candidate.duration_ms) }}
        <template v-if="candidate.bit_rate">{{ candidate.bit_rate }} kbps</template>
      </span>
      <span class="dim">{{ t('version.score', { n: candidate.confidence }) }}</span>
    </label>
    <p v-if="error" class="field-error" role="alert">{{ error }}</p>
    <template #foot>
      <button class="btn-quiet left" :disabled="busy" @click="choose(null)">
        {{ t('version.noneFits') }}
      </button>
      <button class="btn-secondary" :disabled="busy" @click="emit('close')">{{ t('common.cancel') }}</button>
      <button class="btn-primary" :disabled="busy || !selected" @click="choose(selected)">
        {{ t('version.confirm') }}
      </button>
    </template>
  </ModalShell>
</template>

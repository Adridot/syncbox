<script setup lang="ts">
// Several entries of the collection could be this track, or the wrong one was
// picked: the user decides, and the automatic matching never undoes it.
import { useI18n } from 'vue-i18n'

import { formatDuration } from '../lib/tracks'
import { useVersionChoice } from '../lib/useVersionChoice'
import ModalShell from './ModalShell.vue'
import PreviewSleeve from './PreviewSleeve.vue'
import VersionChoice from './VersionChoice.vue'

const props = defineProps<{
  track: {
    title: string | null
    artist: string | null
    duration_ms: number | null
    content_id: string | null
    cover_url?: string | null
  }
  /** address of the track: /api/events/1/tracks/2 or /api/library/tracks/2 */
  path: string
}>()
const emit = defineEmits<{ close: []; chosen: [] }>()
const { t } = useI18n()

const { candidates, selected, busy, error, choose } = useVersionChoice(
  props.path,
  (list) => props.track.content_id ?? list[0]?.content_id ?? null,
  () => emit('chosen'),
)
</script>

<template>
  <ModalShell :title="t('version.title')" :busy="busy" @close="emit('close')">
    <template #context>
      <div class="identity">
        <PreviewSleeve :track="track" />
        <div>
          <span class="dim">{{ t('version.lead') }}</span>
          <h3>{{ track.title || t('track.untitled') }}</h3>
          <p>{{ track.artist }} {{ formatDuration(track.duration_ms) }}</p>
        </div>
      </div>
    </template>
    <p v-if="!candidates && !error" role="status">{{ t('common.loading') }}</p>
    <p v-else-if="candidates && !candidates.length">{{ t('version.none') }}</p>
    <div v-else-if="candidates" role="radiogroup" :aria-label="t('version.panel')">
      <VersionChoice
        v-for="candidate in candidates"
        :key="candidate.content_id"
        v-model="selected"
        :candidate="candidate"
        :candidates="candidates"
        :busy="busy"
        show-score
      />
    </div>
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

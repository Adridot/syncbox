<script setup lang="ts">
// One local recording. The same file can appear under several Rekordbox IDs.
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

import type { MatchCandidate } from '../api/types'
import { fileName, formatDuration, looksSame } from '../lib/tracks'
import { hasShell, revealInFolder } from '../shell'
import Icon from './Icon.vue'
import PreviewSleeve from './PreviewSleeve.vue'

const props = defineProps<{
  candidate: MatchCandidate
  candidates: MatchCandidate[]
  busy: boolean
  showScore?: boolean
}>()
const selected = defineModel<string | null>({ required: true })
const { t } = useI18n()

// Compare the whole shortlist, including the folded group. Show the directory
// only when the file name alone would leave two choices looking identical.
const file = computed(() => {
  const { file_path: path, content_id: id } = props.candidate
  const name = fileName(path)
  const others = props.candidates.filter((one) => one.content_id !== id)
  const duplicate = others.some((one) => looksSame(fileName(one.file_path), name))
  const samePath = !path || others.some((one) => looksSame(one.file_path ?? '', path))
  return {
    name,
    folder: path && duplicate ? path.slice(0, -name.length) : '',
    id: samePath ? id : null,
  }
})
</script>

<template>
  <div class="version">
    <PreviewSleeve :track="candidate" />
    <label class="choice">
      <input v-model="selected" type="radio" name="version" :value="candidate.content_id" :disabled="busy" />
      <span class="recording">
        <b>{{ candidate.title || t('track.untitled') }}</b>
        <span class="length">{{ formatDuration(candidate.duration_ms) }}</span>
        <span class="artist dim">{{ candidate.artist }}</span>
        <span v-if="showScore" class="score dim">{{ t('version.score', { n: candidate.confidence }) }}</span>
        <span class="specs">
          <span v-if="candidate.format">{{ candidate.format }}</span>
          <span v-if="candidate.bit_rate">{{ candidate.bit_rate }} kbps</span>
          <span class="dim">{{ t(`analysis.${candidate.analysed ?? 'unknown'}`) }}</span>
        </span>
        <span class="file" :title="candidate.file_path ?? undefined">
          <span v-if="file.folder" class="path">{{ file.folder }}</span>
          {{ file.name }}<span v-if="file.id" class="dim"> #{{ file.id }}</span>
        </span>
      </span>
    </label>
    <button
      v-if="candidate.file_path && hasShell()"
      type="button"
      class="btn-icon"
      :aria-label="`${t('settings.showFile')} · ${candidate.file_path}`"
      :title="`${t('settings.showFile')} · Finder`"
      @click="revealInFolder(candidate.file_path)"
    >
      <Icon name="folder" />
    </button>
  </div>
</template>

<style scoped>
.version {
  display: flex;
  align-items: center;
  position: relative;
  border-bottom: 1px solid var(--line);
}
.choice {
  min-width: 0;
  flex: 1;
  gap: 9px;
  padding: 10px 8px;
  border: 0;
  border-radius: 0;
}
.choice:hover {
  background: var(--bg-high);
}
.choice:has(input:checked) {
  background: var(--bg-active);
  box-shadow: inset 3px 0 var(--play);
}
.recording {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  column-gap: 8px;
  overflow-wrap: anywhere;
}
.length, .score {
  text-align: right;
}
.length {
  color: var(--text);
  font-weight: 600;
}
.artist, .score, .specs, .file {
  font-size: var(--size-small);
}
.specs, .file {
  grid-column: 1 / -1;
}
.specs {
  display: flex;
  flex-wrap: wrap;
  gap: 2px 6px;
  margin: 4px 0;
}
.specs > :last-child {
  margin-left: auto;
}
.file {
  color: var(--text);
}
.path {
  display: block;
  color: var(--text-dim);
}
.version:has(.btn-icon) .file {
  padding-right: 30px;
}
.btn-icon {
  position: absolute;
  bottom: 4px;
  right: 4px;
}
</style>

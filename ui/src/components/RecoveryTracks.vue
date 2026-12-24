<script setup lang="ts">
// The way out when nothing can prove how a write ended: each track as Rekordbox
// holds it now, and one answer per track. In advance, only where a single answer
// is possible.
import { useI18n } from 'vue-i18n'

import { formatDuration, trackName } from '../lib/tracks'

interface Found {
  title: string | null
  artist: string | null
  file: string | null
  duration_ms: number | null
  file_missing: boolean
}
export interface RecoveryReview {
  kind: 'event' | 'library' | 'duplicate' | 'removal'
  /** duplicate: the copy that was to replace the others */
  keeper: Found | null
  rows: Array<{
    id: string
    title: string | null
    artist: string | null
    duration_ms: number | null
    /** only an applied one can be linked */
    state: 'applied' | 'untagged' | 'unlisted' | 'absent' | 'changed' | 'present'
    found: Found | null
  }>
  /** stands for all of this: the engine refuses an answer about anything else */
  token: string
}
const props = defineProps<{
  review: RecoveryReview
  /** true: this is the right one, it is linked. false: left as it is */
  answers: Record<string, boolean>
  busy: boolean
}>()
const emit = defineEmits<{ answer: [id: string, right: boolean] }>()
const { t } = useI18n()

const { kind: asked } = props.review
const kind = asked === 'duplicate' ? 'copy' : asked === 'removal' ? 'removal' : 'track'
const describe = (one: Found) =>
  [trackName(one) || t('track.untitled'), one.file, formatDuration(one.duration_ms)].filter(Boolean).join(' · ')
</script>

<template>
  <p>{{ t(`recovery.manual.${kind}Intro`) }}</p>
  <p v-if="review.keeper">{{ t('recovery.manual.keeper', { name: describe(review.keeper) }) }}</p>
  <ul>
    <li v-for="row of review.rows" :key="row.id">
      <fieldset :disabled="busy">
        <legend>
          {{ trackName(row) || (row.found && describe(row.found)) || t('track.untitled') }}
          <span v-if="row.duration_ms" class="dim">{{ formatDuration(row.duration_ms) }}</span>
        </legend>
        <p :class="row.state === 'applied' ? 'dim' : 'cue'">{{ t(`recovery.manual.state.${kind}.${row.state}`) }}</p>
        <p v-if="kind !== 'copy' && row.found" class="dim">
          {{ t('recovery.manual.found', { name: describe(row.found) }) }}
        </p>
        <p v-if="row.found?.file_missing && kind === 'track'" class="cue">{{ t('recovery.manual.fileMissing') }}</p>
        <div class="answers">
          <label v-for="right of [true, false]" :key="String(right)">
            <input
              type="radio"
              :name="`recovery-${row.id}`"
              :checked="answers[row.id] === right"
              :disabled="right && row.state !== 'applied'"
              @change="emit('answer', row.id, right)"
            />
            {{ t(`recovery.manual.${kind}${right ? 'Right' : 'Leave'}`) }}
          </label>
        </div>
      </fieldset>
    </li>
  </ul>
</template>

<style scoped>
ul {
  list-style: none;
  padding: 0;
  margin: 0;
  border-top: 1px solid var(--line);
}
li {
  padding: 10px 0;
  border-bottom: 1px solid var(--line);
}
fieldset {
  min-width: 0;
  margin: 0;
  padding: 0;
  border: 0;
  overflow-wrap: anywhere;
}
legend {
  padding: 0;
  color: var(--text);
}
.answers {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 20px;
  margin-top: 6px;
}
label {
  display: flex;
  align-items: center;
  gap: 6px;
  min-height: 24px;
}
label:has(:disabled) {
  opacity: 0.5;
}
</style>

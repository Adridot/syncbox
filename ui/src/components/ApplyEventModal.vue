<script setup lang="ts">
// Freeze the reviewed rows. A download or a rematch can finish while this
// dialog is open, including between the click and the engine taking its lock.
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'

import { ApiError, api } from '../api/client'
import type { EventSummary } from '../api/types'
import { describeError } from '../lib/errors'
import type { EventRow } from '../lib/eventWork'
import { type Counts, sizeOf, wasApplied } from '../lib/groups'
import { formatDuration, trackName } from '../lib/tracks'
import { useStatusStore } from '../stores/status'
import ModalShell from './ModalShell.vue'

const props = defineProps<{ event: EventSummary; counts: Counts; ready: EventRow[]; hidden: number }>()
const emit = defineEmits<{ close: []; stale: []; applied: [n: number, skipped: number] }>()
const { t } = useI18n()
const status = useStatusStore()

const scope = () => ({
  name: props.event.name,
  default_tag: props.event.default_tag,
  created_at: props.event.created_at,
  tracks: props.ready.map(({ track: { id, status, content_id, staging_file_path } }) => ({
    id, status, content_id, staging_file_path,
  })),
})
const review = scope()
const rows = props.ready
const hidden = props.hidden
const again = wasApplied(props.event)
const total = sizeOf(props.counts)
const before = props.counts.applied
const left = total - before - rows.length
const busy = ref(false)
const error = ref('')
const refused = ref(false)
const changed = computed(() => refused.value || JSON.stringify(scope()) !== JSON.stringify(review))
const pageSize = 25
const start = ref(0)
const end = computed(() => Math.min(rows.length, start.value + pageSize))

async function apply() {
  if (busy.value || status.rbOpen || status.recoveryPending || changed.value || !rows.length) return
  busy.value = true
  error.value = ''
  try {
    const result = await api.post<{ applied: number; reclassified_missing?: number[] }>(
      `/api/events/${props.event.id}/${again ? 'reapply' : 'apply'}`,
      { review },
    )
    emit('applied', result.applied, result.reclassified_missing?.length ?? 0)
  } catch (cause) {
    if (cause instanceof ApiError && cause.code === 'stale_snapshot') refused.value = true
    else {
      error.value = describeError(cause)
      if (cause instanceof ApiError && cause.code === 'link_recovery_required') void status.refresh()
    }
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <ModalShell :title="t('apply.title', { name: review.name })" :busy="busy" @close="emit('close')">
    <p>
      {{ t('apply.tracks', rows.length) }}
      {{ t(again ? 'apply.playlistUpdated' : 'apply.playlistCreated', { name: review.name }) }}
    </p>
    <div class="summary">
      <strong>My Tag · Situation / {{ review.default_tag }}</strong>
      <span v-if="hidden" class="cue">{{ t('next.hidden', hidden) }}</span>
    </div>
    <ul>
      <li v-for="{ id, n, track } of rows.slice(start, end)" :key="id">
        <span class="dim">#{{ n }}</span>
        <span>
          {{ trackName(track.matched_version ?? track) || t('track.untitled') }}
          <span v-if="track.status === 'matched' && !track.matched_version" class="cue">
            · {{ t('apply.unknownVersion') }}
          </span>
        </span>
        <span class="dim">{{ formatDuration(track.status === 'matched' ? track.matched_version?.duration_ms ?? null : track.duration_ms) }}</span>
      </li>
    </ul>
    <div v-if="rows.length > pageSize" class="summary">
      <button class="btn-quiet" :disabled="!start" @click="start -= pageSize">{{ t('apply.previous') }}</button>
      <span role="status">{{ start + 1 }}–{{ end }} / {{ rows.length }}</span>
      <button class="btn-quiet" :disabled="end === rows.length" @click="start += pageSize">{{ t('apply.next') }}</button>
    </div>
    <p>{{ t('apply.expected', { before, after: before + rows.length, total }) }}</p>
    <p v-if="left" class="cue">{{ t('apply.left', left) }}</p>
    <p>{{ t('apply.backup') }}</p>
    <p v-if="changed" class="cue" role="alert">{{ t('apply.stale') }}</p>
    <p v-else-if="error" class="field-error" role="alert">{{ error }}</p>
    <template #foot>
      <button class="btn-secondary" :disabled="busy" @click="emit('close')">
        {{ t('common.cancel') }}
      </button>
      <button v-if="changed" class="btn-secondary" :disabled="busy" @click="emit('stale')">
        {{ t('apply.refresh') }}
      </button>
      <button v-else class="btn-play" :disabled="busy || status.rbOpen || status.recoveryPending" @click="apply">
        {{ t(status.rbOpen ? 'status.closeToApply' : busy ? 'apply.busy' : 'apply.confirm') }}
      </button>
    </template>
  </ModalShell>
</template>

<style scoped>
.summary, li {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
}
.summary strong, li > :nth-child(2) {
  flex: 1;
  color: var(--text);
  overflow-wrap: anywhere;
}
ul {
  list-style: none;
  padding: 0;
  margin: 0;
  border-top: 1px solid var(--line);
}
li {
  padding: 7px 0;
  border-bottom: 1px solid var(--line);
}
</style>

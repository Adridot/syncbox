<script setup lang="ts">
// The last look at an event before Rekordbox: its plan, frozen as it was read.
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

import { api } from '../api/client'
import type { EventSummary } from '../api/types'
import { type EventRow, WORKS, inSet } from '../lib/eventWork'
import { wasApplied } from '../lib/groups'
import { useReviewedWrite } from '../lib/reviewedWrite'
import { formatDuration, trackName } from '../lib/tracks'
import { useStatusStore } from '../stores/status'
import ModalShell from './ModalShell.vue'
import PlannedTracks from './PlannedTracks.vue'
import RefusedPlan from './RefusedPlan.vue'

const props = defineProps<{
  event: EventSummary
  /** every row of the event, as it stands now */
  rows: EventRow[]
  /** how many of the ready ones the filter or the search hides */
  hidden: number
  /** reads the event again: what the engine refused is then in `rows`. False
      when it could not be read. */
  reload: () => Promise<boolean>
}>()
const emit = defineEmits<{ close: []; applied: [n: number, ids: number[]] }>()
const { t } = useI18n()
const status = useStatusStore()

// a download that ends meanwhile is no change: it waits for the next send
const freeze = (agreed?: { ready: EventRow[] }) => {
  const ready = props.rows.filter(
    (row) => row.work === 'ready' && (!agreed || agreed.ready.some((one) => one.id === row.id)),
  )
  return {
    ready,
    hidden: props.hidden,
    before: props.rows.filter((row) => row.work === 'applied').length,
    total: props.rows.filter(inSet).length,
    // what stays out, and why
    out: WORKS.filter((work) => work !== 'ready')
      .map((work) => ({ work, rows: props.rows.filter((row) => row.work === work) }))
      .filter((group) => group.rows.length),
    review: {
      name: props.event.name,
      default_tag: props.event.default_tag,
      created_at: props.event.created_at,
      tracks: ready.map(({ track: { id, status, content_id, staging_file_path } }) => ({
        id, status, content_id, staging_file_path,
      })),
    },
  }
}
const again = wasApplied(props.event)
const { plan, busy, error, refused, changed, message, review, apply } = useReviewedWrite({
  freeze,
  reload: props.reload,
  close: () => emit('close'),
  async send({ ready, review: agreed }) {
    const { applied } = await api.post<{ applied: number }>(
      `/api/events/${props.event.id}/${again ? 'reapply' : 'apply'}`,
      { review: agreed },
    )
    emit('applied', applied, ready.map((row) => row.id))
  },
  found({ ready }) {
    const ids = ready.map((row) => row.id)
    const sent = props.rows.filter((row) => ids.includes(row.id) && row.work === 'applied')
    if (sent.length) emit('applied', sent.length, ids)
    return sent.length > 0
  },
})
const difference = (row: EventRow, why: string) =>
  ({ key: row.id, n: row.n, name: trackName(row.track) || t('track.untitled'), why })
/** What is not as reviewed any more, title by title. */
const differences = computed(() => {
  if (!changed.value) return []
  const now = new Map(props.rows.map((row) => [row.id, row]))
  const planned = new Map(plan.value.ready.map((row) => [row.id, row]))
  return [
    ...plan.value.ready.flatMap((row) => {
      const { track, work } = now.get(row.id) ?? {}
      const why = !track || !work ? t('apply.gone')
        : work !== 'ready' ? t(`work.${work}`)
        : track.status !== row.track.status || track.content_id !== row.track.content_id ||
          track.staging_file_path !== row.track.staging_file_path ? t('apply.otherFile')
        : ''
      return why ? [difference(row, why)] : []
    }),
    ...props.rows.filter((row) => row.work === 'ready' && !planned.has(row.id))
      .map((row) => difference(row, t('apply.added'))),
  ]
})
const names = (rows: EventRow[]) =>
  rows.slice(0, 3).map((row) => row.track.title || t('track.untitled')).join(', ') + (rows.length > 3 ? '…' : '')
</script>

<template>
  <ModalShell :title="t('apply.title', { name: plan.review.name })" :busy="busy" @close="emit('close')">
    <template v-if="changed">
      <RefusedPlan
        :message="message"
        :differences="differences"
        :lost="refused === 'lost'"
        :busy="busy"
        @again="review"
      />
    </template>
    <template v-else>
      <p v-if="!plan.ready.length" class="cue" role="status">{{ t('apply.nothing') }}</p>
      <template v-else>
        <p>
          {{ t('apply.tracks', plan.ready.length) }}
          {{ t(again ? 'apply.playlistUpdated' : 'apply.playlistCreated', { name: plan.review.name }) }}
        </p>
        <div class="summary">
          <strong>My Tag · Situation / {{ plan.review.default_tag }}</strong>
          <span v-if="plan.hidden" class="cue">{{ t('next.hidden', plan.hidden) }}</span>
        </div>
        <PlannedTracks v-slot="{ row: { n, track } }" :rows="plan.ready">
          <span class="dim">#{{ n }}</span>
          <span class="what">
            {{ trackName(track.matched_version ?? track) || t('track.untitled') }}
            <span v-if="track.status === 'matched' && !track.matched_version" class="cue">
              · {{ t('apply.unknownVersion') }}
            </span>
            <span class="effect dim">{{ t(track.status === 'ready' ? 'apply.imports' : 'apply.tags') }}</span>
          </span>
          <span class="dim">{{ formatDuration(track.status === 'matched' ? track.matched_version?.duration_ms ?? null : track.duration_ms) }}</span>
        </PlannedTracks>
        <p>{{ t('apply.expected', { before: plan.before, after: plan.before + plan.ready.length, total: plan.total }) }}</p>
      </template>
      <div v-if="plan.out.length" class="out">
        <p>{{ t('apply.left') }}</p>
        <p v-for="group of plan.out" :key="group.work" class="cue">
          {{ t(`work.count.${group.work}`, group.rows.length) }} <span class="dim">· {{ names(group.rows) }}</span>
        </p>
      </div>
      <p v-if="plan.ready.length">{{ t('apply.unchanged') }} {{ t('apply.backup') }}</p>
    </template>
    <p v-if="error" class="field-error" role="alert">{{ error }}</p>
    <template #foot>
      <button class="btn-secondary" :disabled="busy" @click="emit('close')">
        {{ t('common.cancel') }}
      </button>
      <button
        v-if="!changed && plan.ready.length"
        class="btn-play"
        :disabled="busy || status.rbOpen || status.recoveryPending"
        @click="apply"
      >
        {{ t(status.rbOpen ? 'status.closeToApply' : busy ? 'apply.busy' : 'apply.confirm') }}
      </button>
    </template>
  </ModalShell>
</template>

<style scoped>
.summary {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
}
.summary strong {
  flex: 1;
  color: var(--text);
  overflow-wrap: anywhere;
}
</style>

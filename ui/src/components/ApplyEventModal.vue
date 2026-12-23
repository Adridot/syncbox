<script setup lang="ts">
// Freeze the reviewed plan. A download or a rematch can finish while this
// dialog is open, including between the click and the engine taking its lock:
// the difference is shown, and a new plan needs a new agreement.
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'

import { ApiError, NetworkError, api } from '../api/client'
import type { EventSummary } from '../api/types'
import { describeError } from '../lib/errors'
import { type EventRow, WORKS, inSet } from '../lib/eventWork'
import { wasApplied } from '../lib/groups'
import { formatDuration, trackName } from '../lib/tracks'
import { useStatusStore } from '../stores/status'
import ModalShell from './ModalShell.vue'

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

const freeze = () => {
  const ready = props.rows.filter((row) => row.work === 'ready')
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
const plan = ref(freeze())
const again = wasApplied(props.event)
const busy = ref(false)
const error = ref('')
/** stale: the engine refused the plan. lost: it did not answer, the write may
    have happened. unsent: it is back, and nothing had left */
const refused = ref<'stale' | 'lost' | 'unsent' | null>(null)
const changed = computed(
  () => refused.value !== null || JSON.stringify(freeze().review) !== JSON.stringify(plan.value.review),
)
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
      return why ? [{ row, why }] : []
    }),
    ...props.rows.filter((row) => row.work === 'ready' && !planned.has(row.id))
      .map((row) => ({ row, why: t('apply.added') })),
  ]
})
const names = (rows: EventRow[]) =>
  rows.slice(0, 3).map((row) => row.track.title || t('track.untitled')).join(', ') + (rows.length > 3 ? '…' : '')
const pageSize = 25
const start = ref(0)
const end = computed(() => Math.min(plan.value.ready.length, start.value + pageSize))

async function review() {
  busy.value = true
  error.value = ''
  if (refused.value === 'lost') {
    await status.refresh()
    if (!(await settle())) error.value = t('apply.unread')
  } else if (await props.reload()) {
    plan.value = freeze()
    refused.value = null
    start.value = 0
  } else error.value = t('apply.unread') // the old rows cannot make a new plan
  busy.value = false
}

/** the interrupted write already known before this one left */
let known: string | null | undefined
function diagnose() {
  status.diagnosing = true
  emit('close')
}
/** Only the answer was lost: the engine writes all or nothing, and once back
    it knows how it ended. False as long as it cannot tell. */
async function settle(): Promise<boolean> {
  if (status.failures || !(await props.reload())) return false
  const { ready } = plan.value
  const sent = ready.filter(({ id }) => props.rows.some((row) => row.id === id && row.work === 'applied'))
  if (status.recoveryPending || (status.recovery && status.recovery.at !== known)) diagnose()
  else if (sent.length) emit('applied', sent.length, ready.map((row) => row.id))
  else refused.value = 'unsent'
  return true
}
watch(
  () => status.failures,
  (failures) => failures || busy.value || refused.value !== 'lost' || void review(),
)

async function apply() {
  const { ready, review: agreed } = plan.value
  if (busy.value || status.rbOpen || status.recoveryPending || changed.value || !ready.length) return
  busy.value = true
  error.value = ''
  known = status.recovery?.at
  try {
    const { applied } = await api.post<{ applied: number }>(
      `/api/events/${props.event.id}/${again ? 'reapply' : 'apply'}`,
      { review: agreed },
    )
    status.acknowledge()
    emit('applied', applied, ready.map((row) => row.id))
  } catch (cause) {
    if (cause instanceof ApiError && cause.code === 'link_recovery_required') {
      // often provable at once; the diagnosis says how it ended either way
      await status.verify().catch(() => {})
      await props.reload()
      diagnose()
    } else if (cause instanceof NetworkError) {
      refused.value = 'lost'
      await status.refresh()
      await settle()
    } else if (cause instanceof ApiError && cause.code === 'stale_snapshot') {
      refused.value = 'stale'
      await props.reload()
    } else error.value = describeError(cause)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <ModalShell :title="t('apply.title', { name: plan.review.name })" :busy="busy" @close="emit('close')">
    <template v-if="changed">
      <p class="cue" role="alert">{{ t(`apply.${refused ?? 'stale'}`) }}</p>
      <ul v-if="differences.length" :aria-label="t('apply.differences')">
        <li v-for="{ row, why } of differences.slice(0, pageSize)" :key="row.id">
          <span class="dim">#{{ row.n }}</span>
          <span>{{ trackName(row.track) || t('track.untitled') }}</span>
          <span class="cue">{{ why }}</span>
        </li>
      </ul>
      <p v-if="differences.length > pageSize">{{ t('apply.moreDifferences', differences.length - pageSize) }}</p>
      <!-- here, not in the foot: a double click must never land on the button
           that writes -->
      <button class="btn-secondary again" :disabled="busy" @click="review">
        {{ t(refused === 'lost' ? 'recovery.check' : 'apply.refresh') }}
      </button>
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
        <ul>
          <li v-for="{ id, n, track } of plan.ready.slice(start, end)" :key="id">
            <span class="dim">#{{ n }}</span>
            <span>
              {{ trackName(track.matched_version ?? track) || t('track.untitled') }}
              <span v-if="track.status === 'matched' && !track.matched_version" class="cue">
                · {{ t('apply.unknownVersion') }}
              </span>
              <span class="effect dim">{{ t(track.status === 'ready' ? 'apply.imports' : 'apply.tags') }}</span>
            </span>
            <span class="dim">{{ formatDuration(track.status === 'matched' ? track.matched_version?.duration_ms ?? null : track.duration_ms) }}</span>
          </li>
        </ul>
        <div v-if="plan.ready.length > pageSize" class="summary">
          <button class="btn-quiet" :disabled="!start" @click="start -= pageSize">{{ t('apply.previous') }}</button>
          <span role="status">{{ start + 1 }}–{{ end }} / {{ plan.ready.length }}</span>
          <button class="btn-quiet" :disabled="end === plan.ready.length" @click="start += pageSize">{{ t('apply.next') }}</button>
        </div>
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
.effect {
  display: block;
}
.again {
  align-self: flex-start;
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

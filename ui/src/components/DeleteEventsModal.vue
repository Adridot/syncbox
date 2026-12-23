<script setup lang="ts">
// Deletes one or several events, once their fate is spelled out: the engine
// plans each deletion, and only runs a plan identical to the one shown here.
import { computed, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'

import { ApiError, NetworkError, api } from '../api/client'
import type { EventDeletePreview, EventDeleteTrackAction, EventDeleteTrackPlan, EventSummary } from '../api/types'
import { describeError } from '../lib/errors'
import { trackName } from '../lib/tracks'
import { useStatusStore } from '../stores/status'
import ModalShell from './ModalShell.vue'

const props = defineProps<{ events: EventSummary[] }>()
const emit = defineEmits<{ close: []; deleted: [n: number] }>()
const { t } = useI18n()
const status = useStatusStore()

interface Item {
  event: EventSummary
  plan: EventDeletePreview | null
  problem: string
}
const items = ref<Item[]>(props.events.map((event) => ({ event, plan: null, problem: '' })))
const planned = ref(0)
const deleted = ref(0)
const busy = ref(false)
const error = ref('')
/** the engine did not answer: the deletion may have happened */
const lost = ref(false)

const loading = computed(() => planned.value < props.events.length)
const ready = computed(() => items.value.filter((item) => item.plan && !item.problem))
const blocked = computed(() => items.value.filter((item) => item.problem))
/** cut short once: Rekordbox is done with them, only their folder is left */
const cleaning = computed(() => ready.value.filter((item) => item.plan!.resume === 'cleanup'))
const whole = computed(() => ready.value.filter((item) => item.plan!.resume !== 'cleanup'))
/** those Rekordbox knows about: the others were never sent */
const sent = computed(() => whole.value.filter((item) => item.plan!.needs_rekordbox))
/** an event that was never sent leaves without Rekordbox */
const blockedByRb = computed(() => status.rbOpen && ready.value.some((item) => item.plan!.needs_rekordbox))
const unsent = computed(() => whole.value.length - sent.value.length)
/** The files that go to the trash. Of a track that is moved, only the place it
    leaves: its audio is in the collection by then. */
function trashedBy(plan: EventDeletePreview): string[] {
  if (plan.left) return plan.left.trash
  const moved = new Set(
    plan.tracks.filter((one) => one.action === 'migrate_to_collection').map((one) => one.source_path),
  )
  return plan.expected_file_deletions.filter((path) => !moved.has(path))
}
const files = computed(() => ready.value.flatMap((item) => trashedBy(item.plan!)))
const kept = computed(() => cleaning.value.flatMap((item) => item.plan!.left?.keep ?? []))
/** those no deleted track explains: never sent, set aside, outside the list */
const loose = computed(() => {
  const played = new Set(whole.value.flatMap((item) => item.plan!.tracks.map((one) => one.source_path)))
  return whole.value.flatMap((item) => trashedBy(item.plan!)).filter((path) => !played.has(path))
})
/** All that a deletion takes away for good, or leaves behind: the files, and
    the tracks, that another event deleted before may have kept until then. */
const effects = (plan: EventDeletePreview) => [
  ...trashedBy(plan),
  ...plan.tracks.filter((one) => one.action === 'delete_with_event').map((one) => `track ${one.content_id}`),
  ...(plan.left?.keep ?? []).map((one) => `kept ${one.path}`),
]
const tracksOf = (...actions: EventDeleteTrackAction[]) =>
  whole.value.flatMap((item) => item.plan!.tracks).filter((track) => actions.includes(track.action))
const fates = computed(() =>
  [
    { key: 'tracksDeleted', tracks: tracksOf('delete_with_event') },
    { key: 'tracksMoved', tracks: tracksOf('migrate_to_collection') },
    { key: 'tracksKept', tracks: tracksOf('keep_in_place', 'already_permanent') },
  ].filter((fate) => fate.tracks.length),
)
/** what keeps a track: its other tags and playlists, or who else counts on it */
const keepers = (track: EventDeleteTrackPlan) =>
  track.action === 'migrate_to_collection'
    ? [
        ...new Set([...(track.retaining_mytags ?? []), ...(track.playlists ?? []), ...(track.used_by ?? [])]),
      ].join(', ')
    : ''

const url = (event: EventSummary) => `/api/events/${event.id}/delete`

async function plan(item: Item) {
  try {
    item.plan = await api.post<EventDeletePreview>(url(item.event), {})
    item.problem = (item.plan.unresolved ?? [])
      .map((issue) =>
        t(`deleteEvents.issue.${issue.kind}`, {
          track: trackName(issue),
          names: (issue.used_by ?? []).join(', '),
        }),
      )
      .join(' ')
  } catch (cause) {
    item.plan = null
    item.problem = describeError(cause)
  }
}
onMounted(async () => {
  for (const item of items.value) {
    await plan(item)
    planned.value += 1
  }
})

async function confirm() {
  busy.value = true
  error.value = ''
  const queue = [...ready.value]
  let current = queue[0]
  try {
    for (const item of queue) {
      current = item
      // The previous deletion changed Rekordbox: plan again, and go on only if
      // nothing more than announced would be lost.
      if (item !== queue[0]) {
        const announced = new Set(effects(item.plan!))
        await plan(item)
        if (item.problem) continue
        if (effects(item.plan!).some((one) => !announced.has(one))) {
          error.value = t('deleteEvents.changed')
          return
        }
      }
      await api.post(url(item.event), { dry_run: false, plan: item.plan })
      deleted.value += 1
      items.value = items.value.filter((other) => other !== item)
    }
    if (!blocked.value.length) emit('deleted', deleted.value)
  } catch (cause) {
    if (cause instanceof NetworkError) {
      lost.value = true
      error.value = t('deleteEvents.lost')
      await status.refresh()
      if (!status.failures) close()
      return
    }
    // what is shown is planned again: agreed to anew, or left to finish
    await plan(current)
    error.value =
      current.plan?.resume === 'cleanup' ? t('deleteEvents.cut')
      : cause instanceof ApiError && cause.code === 'stale_snapshot' ? t(deleted.value ? 'deleteEvents.staleNext' : 'deleteEvents.stale')
      : describeError(cause)
  } finally {
    busy.value = false
  }
}
const close = () => (deleted.value ? emit('deleted', deleted.value) : emit('close'))
// Once the engine is back, the list tells how it ended.
watch(
  () => status.failures,
  (failures) => failures || !lost.value || close(),
)
</script>

<template>
  <ModalShell
    :title="
      events.length === 1
        ? t(cleaning.length ? 'deleteEvents.titleResume' : 'deleteEvents.titleOne', { name: events[0].name })
        : t('deleteEvents.title', events.length)
    "
    :busy="busy"
    @close="close"
  >
    <!-- always there: a status that appears with its text is not read out -->
    <p role="status" :class="{ 'sr-only': !loading && (!deleted || busy) }">
      {{
        loading
          ? t('deleteEvents.planning', { n: planned + 1, total: events.length })
          : lost || busy ? '' : deleted ? t('deleteEvents.done', deleted) : t(blocked.length ? 'common.checkedBlocked' : 'common.checked')
      }}
    </p>
    <template v-if="!loading && !lost">
      <ul v-if="events.length > 1 && ready.length">
        <li v-for="item in ready" :key="item.event.id">{{ item.event.name }}</li>
      </ul>
      <template v-if="ready.length">
        <p v-for="item in cleaning" :key="`cleaning-${item.event.id}`">
          {{ t('deleteEvents.resumeCleanup', { name: item.event.name }) }}
        </p>
        <p v-if="whole.some((item) => item.plan!.resume)">{{ t('deleteEvents.resumeRetry') }}</p>
        <p v-if="sent.length">{{ t('deleteEvents.playlist', sent.length) }}</p>
        <p v-if="unsent">{{ t('deleteEvents.unsent', unsent) }}</p>
        <details v-for="{ key, tracks } in fates" :key="key">
          <summary :class="{ stop: key === 'tracksDeleted' }">
            {{ t(`deleteEvents.${key}`, tracks.length) }}
          </summary>
          <ul>
            <li v-for="track in tracks" :key="track.content_id">
              {{ trackName(track) || t('track.untitled') }}
              <span v-if="keepers(track)" class="dim">{{ t('deleteEvents.keptFor', { names: keepers(track) }) }}</span>
            </li>
          </ul>
        </details>
        <p v-if="loose.length" class="stop">{{ t('deleteEvents.looseFiles', loose.length) }}</p>
        <template v-if="kept.length">
          <p class="cue">{{ t('deleteEvents.left', kept.length) }}</p>
          <ul>
            <li v-for="file in kept" :key="file.path" class="path">
              {{ file.path }}
              <span class="dim">{{
                file.used_by.length
                  ? t('deleteEvents.keptFor', { names: file.used_by.join(', ') })
                  : t(`deleteEvents.leftBecause.${file.reason}`)
              }}</span>
            </li>
          </ul>
        </template>
        <p v-if="sent.length">{{ t(files.length ? 'deleteEvents.backupNoAudio' : 'deleteEvents.backup') }}</p>
        <details v-if="files.length">
          <summary>{{ t('deleteEvents.files', files.length) }}</summary>
          <div v-for="file in files" :key="file" class="path">{{ file }}</div>
        </details>
      </template>
      <p v-for="item in blocked" :key="item.event.id" class="cue">
        {{ t('deleteEvents.blocked', { name: item.event.name }) }} {{ item.problem }}
      </p>
    </template>
    <p v-if="error" class="field-error" role="alert">{{ error }}</p>
    <template #foot>
      <button class="btn-secondary" :disabled="busy" @click="close">
        {{ t(deleted || lost ? 'common.close' : 'common.cancel') }}
      </button>
      <button
        v-if="!lost && (loading || ready.length || !deleted)"
        class="btn-danger"
        :disabled="busy || loading || blockedByRb || !ready.length"
        @click="confirm"
      >
        <template v-if="blockedByRb">{{ t('status.closeFirst') }}</template>
        <template v-else-if="busy">
          {{ t('deleteEvents.busy', { n: deleted + 1, total: deleted + ready.length }) }}
        </template>
        <template v-else-if="ready.length && !whole.length">{{ t('deleteEvents.finish') }}</template>
        <template v-else>{{ t('deleteEvents.confirm', ready.length || blocked.length) }}</template>
      </button>
    </template>
  </ModalShell>
</template>

<style scoped>
ul {
  margin: 0;
  padding-left: 18px;
  color: var(--text);
}
summary {
  cursor: pointer;
}
</style>

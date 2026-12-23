<script setup lang="ts">
// Takes tracks out of an event. Same contract as deleting an event: the plan
// shown is the plan executed, and a new plan needs a new agreement.
import { computed, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'

import { ApiError, NetworkError, api } from '../api/client'
import type { EventRemovalTrackPlan, EventSummary, EventTrackRemovalPlan } from '../api/types'
import { describeError } from '../lib/errors'
import { trackName } from '../lib/tracks'
import { useStatusStore } from '../stores/status'
import ModalShell from './ModalShell.vue'

const props = defineProps<{ event: EventSummary; trackIds: number[] }>()
const emit = defineEmits<{ close: []; removed: [n: number, kept: number]; interrupted: [] }>()
const { t, te } = useI18n()
const status = useStatusStore()

const url = `/api/events/${props.event.id}/tracks/remove`
const plan = ref<EventTrackRemovalPlan | null>(null)
const busy = ref(false)
const error = ref('')
/** the engine did not answer: the removal may have happened */
const lost = ref(false)

/** One sentence per fate, from what really happens to its entry and its file:
    either can be shared with a track that stays, here or in another event. */
const written = computed(() => new Set(plan.value?.entries.map((entry) => entry.content_id)))
function fateOf(track: EventRemovalTrackPlan): string {
  if (track.action === 'delete_with_event') return track.file_deleted ? 'delete_with_event' : 'entry_only'
  if (track.action === 'never_applied')
    return track.file_deleted ? 'never_applied' : track.shared_with_kept_track ? 'file_kept' : 'list_only'
  if (track.content_id && written.value.has(track.content_id)) return 'keep_in_place'
  return track.shared_with_kept_track ? 'shared' : 'already_out'
}
const FATES = [
  'delete_with_event', 'entry_only', 'never_applied', 'file_kept', 'list_only', 'keep_in_place', 'shared',
  'already_out',
]
const fates = computed(() => {
  const groups = new Map<string, EventRemovalTrackPlan[]>()
  for (const track of plan.value?.tracks ?? []) {
    const fate = fateOf(track)
    if (!groups.get(fate)?.push(track)) groups.set(fate, [track])
  }
  return FATES.filter((fate) => groups.has(fate))
    .map((fate) => ({ fate, tracks: groups.get(fate)! }))
})
const issues = computed(() => plan.value?.unresolved ?? [])
const files = computed(() => plan.value?.expected_file_deletions ?? [])
const blocked = computed(() => Boolean(plan.value?.needs_rekordbox) && status.rbOpen)
const say = (key: string, values: Record<string, unknown>, fallback: string) =>
  te(key) ? t(key, values) : fallback

async function look() {
  busy.value = true
  try {
    plan.value = await api.post<EventTrackRemovalPlan>(url, {
      track_ids: props.trackIds,
      dry_run: true,
    })
  } catch (cause) {
    plan.value = null
    error.value = describeError(cause)
  } finally {
    busy.value = false
  }
}
onMounted(look)

// Only the answer was lost: once the engine is back, the list tells.
watch(
  () => status.failures,
  (failures) => failures || !lost.value || emit('interrupted'),
)

async function confirm() {
  busy.value = true
  error.value = ''
  try {
    const { kept_files: kept = [] } = await api.post<{ kept_files?: unknown[] }>(url, {
      track_ids: props.trackIds,
      dry_run: false,
      plan: plan.value,
    })
    status.acknowledge()
    emit('removed', props.trackIds.length, kept.length)
  } catch (cause) {
    const code = cause instanceof ApiError ? cause.code : ''
    if (code === 'link_recovery_required') {
      // often provable at once; the diagnosis says how it ended either way
      await status.verify().catch(() => {})
      emit('interrupted')
    } else if (cause instanceof NetworkError) {
      lost.value = true
      error.value = t('removeTracks.lost')
      await status.refresh()
      if (!status.failures) emit('interrupted')
    } else if (code === 'stale_snapshot') {
      await look()
      if (!error.value) error.value = t('removeTracks.changed')
    } else error.value = describeError(cause)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <ModalShell
    :title="t('removeTracks.title', { n: trackIds.length, name: event.name }, trackIds.length)"
    :busy="busy"
    @close="emit('close')"
  >
    <!-- always there: a status that appears with its text is not read out -->
    <p role="status" :class="{ 'sr-only': plan || error }">
      {{
        plan ? (busy ? '' : t(issues.length ? 'common.checkedBlocked' : 'common.checked'))
        : error ? '' : t('common.loading')
      }}
    </p>
    <section v-for="{ fate, tracks } in fates" :key="fate">
      <p :class="{ stop: fate === 'delete_with_event' }">
        {{ t(`removeTracks.fate.${fate}`, tracks.length) }}
      </p>
      <ul>
        <li v-for="track in tracks" :key="track.track_id">
          {{ trackName(track) || t('track.untitled') }}
          <span v-if="track.used_by?.length" class="dim">{{
            t('removeTracks.usedBy', { names: track.used_by.join(', ') })
          }}</span>
        </li>
      </ul>
    </section>
    <section v-for="issue in issues" :key="issue.id">
      <p class="cue">
        {{
          say(
            `removeTracks.issue.${issue.kind}`,
            {
              track: trackName(issue),
              tags: (issue.retaining_mytags ?? []).join(', '),
              names: (issue.used_by ?? issue.playlists ?? []).join(', '),
            },
            `${trackName(issue)}: ${issue.kind}`,
          )
        }}
      </p>
      <ul>
        <li v-for="option in issue.resolution_options" :key="option">
          {{ say(`removeTracks.option.${option}`, {}, option) }}
        </li>
      </ul>
    </section>
    <details v-if="files.length">
      <summary>{{ t('deleteEvents.files', files.length) }}</summary>
      <div v-for="file in files" :key="file" class="path">{{ file }}</div>
    </details>
    <p v-if="plan?.needs_rekordbox">{{ t(files.length ? 'deleteEvents.backupNoAudio' : 'deleteEvents.backup') }}</p>
    <p v-if="error" class="field-error" role="alert">{{ error }}</p>
    <template #foot>
      <button class="btn-secondary" :disabled="busy" @click="emit('close')">
        {{ t(lost ? 'common.close' : 'common.cancel') }}
      </button>
      <button
        v-if="!lost"
        class="btn-danger"
        :disabled="busy || blocked || !plan || issues.length > 0"
        @click="confirm"
      >
        {{ blocked ? t('status.closeFirst') : t('removeTracks.confirm', trackIds.length) }}
      </button>
    </template>
  </ModalShell>
</template>

<style scoped>
ul {
  margin: 4px 0 0;
  padding-left: 18px;
}
summary {
  cursor: pointer;
}
</style>

<script setup lang="ts">
// Takes tracks out of an event that was already written to Rekordbox. Same
// contract as deleting an event: the plan shown is the plan executed.
import { computed, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'

import { api } from '../api/client'
import type { EventRemovalTrackPlan, EventSummary, EventTrackRemovalPlan } from '../api/types'
import { describeError } from '../lib/errors'
import { trackName } from '../lib/tracks'
import { useStatusStore } from '../stores/status'
import ModalShell from './ModalShell.vue'

const props = defineProps<{ event: EventSummary; trackIds: number[] }>()
const emit = defineEmits<{ close: []; removed: [n: number] }>()
const { t, te } = useI18n()
const status = useStatusStore()

const url = `/api/events/${props.event.id}/tracks/remove`
const plan = ref<EventTrackRemovalPlan | null>(null)
const busy = ref(false)
const error = ref('')

/** One sentence per fate. A track that shares its entry or its file with one
    that stays is only taken off the list, whatever its action says. */
const fates = computed(() => {
  const groups = new Map<string, EventRemovalTrackPlan[]>()
  for (const track of plan.value?.tracks ?? []) {
    const fate = track.shared_with_kept_track
      ? 'shared'
      : track.action === 'already_permanent'
        ? 'keep_in_place'
        : track.action
    groups.set(fate, [...(groups.get(fate) ?? []), track])
  }
  return ['delete_with_event', 'never_applied', 'keep_in_place', 'shared']
    .filter((fate) => groups.has(fate))
    .map((fate) => ({ fate, tracks: groups.get(fate)! }))
})
const issues = computed(() => plan.value?.unresolved ?? [])
const files = computed(() => plan.value?.expected_file_deletions ?? [])
const blocked = computed(() => Boolean(plan.value?.needs_rekordbox) && status.rbOpen)
const say = (key: string, values: Record<string, unknown>, fallback: string) =>
  te(key) ? t(key, values) : fallback

onMounted(async () => {
  try {
    plan.value = await api.post<EventTrackRemovalPlan>(url, {
      track_ids: props.trackIds,
      dry_run: true,
    })
  } catch (cause) {
    error.value = describeError(cause)
  }
})

async function confirm() {
  busy.value = true
  error.value = ''
  try {
    await api.post(url, { track_ids: props.trackIds, dry_run: false, plan: plan.value })
    emit('removed', props.trackIds.length)
  } catch (cause) {
    error.value = describeError(cause)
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
    <p v-if="!plan && !error">{{ t('common.loading') }}</p>
    <section v-for="{ fate, tracks } in fates" :key="fate">
      <p :class="{ stop: fate === 'delete_with_event' }">
        {{ t(`removeTracks.fate.${fate}`, tracks.length) }}
      </p>
      <ul>
        <li v-for="track in tracks" :key="track.track_id">{{ trackName(track) }}</li>
      </ul>
    </section>
    <section v-for="issue in issues" :key="issue.id">
      <p class="cue">
        {{
          say(
            `removeTracks.issue.${issue.kind}`,
            { track: trackName(issue), tags: issue.retaining_mytags.join(', ') },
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
    <p v-if="plan?.needs_rekordbox">{{ t('deleteEvents.backup') }}</p>
    <p v-if="error" class="field-error" role="alert">{{ error }}</p>
    <template #foot>
      <button class="btn-secondary" :disabled="busy" @click="emit('close')">
        {{ t('common.cancel') }}
      </button>
      <button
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

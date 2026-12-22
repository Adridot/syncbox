<script setup lang="ts">
// Deletes one or several events, once their fate is spelled out: the engine
// plans each deletion, and only runs a plan identical to the one shown here.
import { computed, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'

import { api } from '../api/client'
import type { EventDeletePreview, EventDeleteTrackAction, EventSummary } from '../api/types'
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

const loading = computed(() => planned.value < props.events.length)
const ready = computed(() => items.value.filter((item) => item.plan && !item.problem))
const blocked = computed(() => items.value.filter((item) => item.problem))
const files = computed(() => ready.value.flatMap((item) => item.plan!.expected_file_deletions))
const count = (...actions: EventDeleteTrackAction[]) =>
  ready.value
    .flatMap((item) => item.plan!.tracks)
    .filter((track) => actions.includes(track.action)).length

const url = (event: EventSummary) => `/api/events/${event.id}/delete`

async function plan(item: Item) {
  try {
    item.plan = await api.post<EventDeletePreview>(url(item.event), {})
    item.problem = (item.plan.unresolved ?? [])
      .map((issue) => t(`deleteEvents.issue.${issue.kind}`, { track: trackName(issue) }))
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
  try {
    for (const item of queue) {
      // The previous deletion changed Rekordbox: plan again, and go on only if
      // nothing more than announced would be lost.
      if (item !== queue[0]) {
        const announced = new Set(item.plan!.expected_file_deletions)
        await plan(item)
        if (item.problem) continue
        if (item.plan!.expected_file_deletions.some((path) => !announced.has(path))) {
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
    error.value = describeError(cause)
  } finally {
    busy.value = false
  }
}
const close = () => (deleted.value ? emit('deleted', deleted.value) : emit('close'))
</script>

<template>
  <ModalShell
    :title="
      events.length === 1
        ? t('deleteEvents.titleOne', { name: events[0].name })
        : t('deleteEvents.title', events.length)
    "
    :busy="busy"
    @close="close"
  >
    <p v-if="loading" role="status">
      {{ t('deleteEvents.planning', { n: planned + 1, total: events.length }) }}
    </p>
    <template v-else>
      <ul v-if="events.length > 1 && ready.length">
        <li v-for="item in ready" :key="item.event.id">{{ item.event.name }}</li>
      </ul>
      <template v-if="ready.length">
        <p>{{ t('deleteEvents.playlist', ready.length) }}</p>
        <p v-if="count('delete_with_event')" class="stop">
          {{ t('deleteEvents.tracksDeleted', count('delete_with_event')) }}
        </p>
        <p v-if="count('migrate_to_collection')">
          {{ t('deleteEvents.tracksMoved', count('migrate_to_collection')) }}
        </p>
        <p v-if="count('keep_in_place', 'already_permanent')">
          {{ t('deleteEvents.tracksKept', count('keep_in_place', 'already_permanent')) }}
        </p>
        <p>{{ t('deleteEvents.backup') }}</p>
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
        {{ t(deleted ? 'common.close' : 'common.cancel') }}
      </button>
      <button
        class="btn-danger"
        :disabled="busy || loading || status.rbOpen || !ready.length"
        @click="confirm"
      >
        <template v-if="status.rbOpen">{{ t('status.closeFirst') }}</template>
        <template v-else-if="busy">
          {{ t('deleteEvents.busy', { n: deleted + 1, total: deleted + ready.length }) }}
        </template>
        <template v-else>{{ t('deleteEvents.confirm', ready.length) }}</template>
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

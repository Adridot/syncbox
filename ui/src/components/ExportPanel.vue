<script setup lang="ts">
// What the export of a set would write, before it does. The list beside it stays
// the reference: this only counts, and names what stays out. The plan is the
// one the engine will write or refuse; another one needs a new agreement.
import { computed, onMounted, ref, useTemplateRef, watch } from 'vue'
import { useI18n } from 'vue-i18n'

import { ApiError, NetworkError, api } from '../api/client'
import type { PerformanceDetail, PerformanceExport, PerformanceExportPlan } from '../api/types'
import { describeError } from '../lib/errors'
import { trackName } from '../lib/tracks'
import { useStatusStore } from '../stores/status'
import RefusedPlan from './RefusedPlan.vue'
import SidePanel from './SidePanel.vue'

const props = defineProps<{ performance: PerformanceDetail; undated: boolean }>()
/** read by the list, that marks its rows with it */
const plan = defineModel<PerformanceExportPlan | null>('plan', { required: true })
/** the plan that was sent and got no answer: the screen keeps it when this
    closes, so that the same set is never offered again before it is settled */
const sent = defineModel<PerformanceExportPlan | null>('sent', { required: true })
/** neither this nor the set can be left meanwhile */
const writing = defineModel<boolean>('writing', { required: true })
const emit = defineEmits<{ close: []; created: [done: PerformanceExport] }>()
const { t } = useI18n()
const status = useStatusStore()

const url = `/api/performances/${props.performance.id}/export-playlist`
const SHOWN = 10
/* The button that writes comes under the pointer that asked for the review: the
   second click of a double click must not reach it.
   ponytail: the default delay of macOS, longer if someone set theirs slower */
const DOUBLE_CLICK_MS = 500
const ready = ref(false)
const busy = ref(false)
const error = ref('')
/** stale: not what was read any more. lost: no answer, it may be written.
    unsent: the engine is back, and nothing was */
const refused = ref<'stale' | 'lost' | 'unsent' | null>(null)
/** what it would be now, until the user looks at it */
const next = ref<PerformanceExportPlan | null>(null)

type Planned = PerformanceExportPlan['tracks'][number]
const included = (tracks: Planned[]) => tracks.filter((track) => track.action !== 'missing')
const counted = computed(() => {
  const tracks = plan.value?.tracks ?? []
  const inside = included(tracks)
  return {
    inside: inside.length,
    repeats: inside.length - new Set(inside.map((track) => track.content_id)).size,
    streamed: inside.filter((track) => track.action !== 'keep').length,
    missing: tracks.filter((track) => track.action === 'missing'),
  }
})
const places = computed(
  () => new Map(props.performance.tracks.map((track, index) => [track.uuid, { n: index + 1, track }])),
)
function nameOf(uuid: string) {
  const found = places.value.get(uuid)
  return { n: found?.n, name: (found && trackName(found.track)) || t('performances.unknownTrack') }
}
const differences = computed(() => {
  if (!plan.value || !next.value) return []
  const now = new Map(next.value.tracks.map((track) => [track.uuid, track]))
  const planned = new Set(plan.value.tracks.map((track) => track.uuid))
  const difference = (uuid: string, why: string) => ({ key: uuid, ...nameOf(uuid), why })
  return [
    ...plan.value.tracks.flatMap((track) => {
      const found = now.get(track.uuid)
      if (JSON.stringify(found) === JSON.stringify(track)) return []
      const why = !found ? 'export.gone'
        : found.action === track.action ? 'apply.otherFile'
        : `export.action.${found.action}`
      return [difference(track.uuid, t(why))]
    }),
    ...next.value.tracks.filter(({ uuid }) => !planned.has(uuid)).map(({ uuid }) => difference(uuid, t('export.added'))),
  ]
})

function announce(done: PerformanceExport) {
  status.acknowledge()
  emit('created', done)
}

const read = () => api.get<PerformanceExportPlan>(url)
/** The first reading, or the new plan once the user asked to see it. */
async function review() {
  busy.value = true
  error.value = ''
  try {
    plan.value = await read()
    next.value = null
    refused.value = null
  } catch (cause) {
    error.value = describeError(cause)
  } finally {
    busy.value = false
  }
}
/** Has the plan changed since it was read? Never replaces it by itself: the
    button that writes would then write something nobody read. */
async function compare() {
  if (refused.value === 'lost' && plan.value) {
    const { playlist, folder } = plan.value
    const { written } = await api.get<{ written: boolean }>(`${url}?written=${encodeURIComponent(playlist)}`)
    sent.value = null
    if (written) return announce({ playlist, folder, tracks: counted.value.inside })
    refused.value = 'unsent'
  }
  const now = await read()
  next.value = now
  if (refused.value === 'unsent') return
  if (JSON.stringify(now) !== JSON.stringify(plan.value)) refused.value = 'stale'
}
const check = () => compare().catch((cause) => void (error.value = describeError(cause)))
/** Only the answer was lost: once the engine is back, the collection tells. */
async function settle() {
  busy.value = true
  error.value = ''
  await status.refresh()
  if (!status.failures) await check()
  busy.value = false
}

onMounted(async () => {
  if (sent.value) {
    plan.value = sent.value
    refused.value = 'lost'
    await settle()
  } else await review()
  setTimeout(() => (ready.value = true), DOUBLE_CLICK_MS)
})
watch(
  () => [props.performance.name, props.performance.played_on, props.performance.track_count],
  () => plan.value && !busy.value && refused.value !== 'lost' && void check(),
)
watch(
  () => status.failures,
  (failures) => failures || busy.value || refused.value !== 'lost' || void check(),
)

// the button that was pressed goes away with what it was about: the keyboard
// stays in the panel, and Escape with it
const panel = useTemplateRef('panel')
watch(
  [plan, refused],
  () => document.activeElement === document.body && panel.value?.$el.focus({ preventScroll: true }),
  { flush: 'post' },
)

async function create() {
  if (!ready.value || busy.value || refused.value || !plan.value || status.rbOpen || status.recoveryPending) return
  busy.value = true
  writing.value = true
  error.value = ''
  try {
    announce(await api.post<PerformanceExport>(url, { plan: plan.value }))
  } catch (cause) {
    if (cause instanceof NetworkError) {
      refused.value = 'lost'
      sent.value = plan.value
      writing.value = false
      await settle()
    } else if (cause instanceof ApiError && cause.code === 'stale_snapshot') {
      refused.value = 'stale'
      await check()
    } else error.value = describeError(cause)
  } finally {
    busy.value = false
    writing.value = false
  }
}
</script>

<template>
  <SidePanel ref="panel" :title="t('export.title')" :busy="writing" @close="emit('close')">
    <p v-if="error" class="field-error" role="alert">
      {{ error }}
      <button v-if="!plan" class="btn-secondary" :disabled="busy" @click="review">{{ t('common.retry') }}</button>
    </p>
    <p v-else-if="!plan" class="dim" role="status">{{ t('common.loading') }}</p>

    <template v-if="plan && refused">
      <RefusedPlan
        :message="t(refused === 'stale' ? 'plan.stale' : `export.${refused}`)"
        :differences="differences"
        :lost="refused === 'lost'"
        :busy="busy"
        @again="refused === 'lost' ? settle() : review()"
      >
        <p v-if="next && next.playlist !== plan.playlist">{{ t('export.renamed', { name: next.playlist }) }}</p>
      </RefusedPlan>
    </template>

    <template v-else-if="plan">
      <div>
        <h2>{{ plan.playlist }}</h2>
        <p class="dim">{{ t('export.place', { folder: plan.folder }) }}</p>
      </div>
      <p v-if="undated" class="cue">{{ t('export.undated') }}</p>
      <dl>
        <div><dt>{{ t('export.tracks') }}</dt><dd>{{ counted.inside }}</dd></div>
        <div><dt>{{ t('export.order') }}</dt><dd>{{ t('export.playback') }}</dd></div>
        <div v-if="counted.repeats">
          <dt>{{ t('export.repeats') }}</dt><dd>{{ t('export.repeated', counted.repeats) }}</dd>
        </div>
        <div v-if="counted.streamed"><dt>{{ t('export.streamed') }}</dt><dd>{{ counted.streamed }}</dd></div>
      </dl>
      <p v-if="!counted.inside" class="cue">{{ t('export.nothing') }}</p>
      <template v-else-if="counted.missing.length">
        <p class="cue">{{ t('export.missing', counted.missing.length) }}</p>
        <ul>
          <li v-for="{ uuid } in counted.missing.slice(0, SHOWN)" :key="uuid">
            <span class="dim">{{ nameOf(uuid).n }}</span><span>{{ nameOf(uuid).name }}</span>
          </li>
        </ul>
        <p v-if="counted.missing.length > SHOWN">{{ t('export.more', counted.missing.length - SHOWN) }}</p>
      </template>
      <p class="dim">{{ t('export.unchanged') }}</p>
    </template>

    <template v-if="plan && !refused && counted.inside" #foot>
      <button class="btn-primary" :disabled="!ready || busy || status.rbOpen || status.recoveryPending" @click="create">
        {{ status.rbOpen ? t('status.closeFirst') : busy ? t('export.busy') : t('export.confirm', counted.inside) }}
      </button>
    </template>
  </SidePanel>
</template>

<style scoped>
dl,
ul {
  margin: 0;
  padding: 0;
  border-top: 1px solid var(--line);
  list-style: none;
}
dl > div,
li {
  display: flex;
  gap: 12px;
  padding: 7px 0;
  border-bottom: 1px solid var(--line);
}
dt,
li > :nth-child(2) {
  flex: 1;
  min-width: 0;
}
dt {
  color: var(--text-soft);
}
dd {
  margin: 0;
  text-align: right;
}
</style>

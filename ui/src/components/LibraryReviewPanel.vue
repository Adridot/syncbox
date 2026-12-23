<script setup lang="ts">
// The last look before tags are written, beside the list they come from; then,
// in its place, what became of each track.
import { computed, ref, useTemplateRef, watch } from 'vue'
import { useI18n } from 'vue-i18n'

import { api } from '../api/client'
import { WORKS } from '../lib/eventWork'
import { type LibraryRow, isPending, tagsToAdd } from '../lib/libraryWork'
import { useDoubleClickGuard, useReviewedWrite } from '../lib/reviewedWrite'
import { trackName } from '../lib/tracks'
import { useStatusStore } from '../stores/status'
import PlannedTracks from './PlannedTracks.vue'
import RefusedPlan from './RefusedPlan.vue'
import SidePanel from './SidePanel.vue'

const props = defineProps<{
  /** every followed track, as it stands now */
  rows: LibraryRow[]
  /** the tracks the button counted */
  ids: number[]
  /** the filter or the search hides it, now */
  isHidden: (row: LibraryRow) => boolean
  nameOf: (sourceId: number) => string
  /** the playlists that could not be read: they may hold more */
  unread: string[]
  reload: () => Promise<boolean>
}>()
/** neither this nor the list can be left meanwhile */
const writing = defineModel<boolean>('writing', { required: true })
const emit = defineEmits<{ close: []; written: [] }>()
const { t } = useI18n()
const status = useStatusStore()
/** false as long as a double click could still reach the button */
const armed = useDoubleClickGuard()

const asked = new Set(props.ids)
const freeze = () => {
  const ready = props.rows.filter((row) => row.work === 'ready' && asked.has(row.id))
  return {
    ready,
    hidden: ready.filter(props.isHidden).length,
    // what stays out, and why
    out: WORKS.filter(isPending)
      .map((work) => ({ work, rows: props.rows.filter((row) => row.work === work && !ready.includes(row)) }))
      .filter((group) => group.rows.length),
    review: {
      tracks: ready.map(({ track: { id, status, content_id, staging_file_path, tags, missing_tags } }) => ({
        id, status, content_id, staging_file_path, tags, missing_tags,
      })),
    },
  }
}
type Plan = ReturnType<typeof freeze>
/** once written: the tracks that did not go, though they were planned */
const lost = ref<Set<number> | null>(null)
const { plan, busy, error, over, refused, changed, message, review, apply } = useReviewedWrite<Plan>({
  freeze,
  reload: props.reload,
  close: () => emit('close'),
  async send({ review: agreed }) {
    const { reclassified_missing = [] } = await api.post<{ imported: number; reclassified_missing: number[] }>(
      '/api/library/apply',
      { review: agreed },
    )
    tell(reclassified_missing)
  },
  found({ ready }) {
    const now = new Map(props.rows.map((row) => [row.id, row]))
    // The tags may not be readable just now. The engine marks its own tracks
    // when it writes, all of them or none: one that it marked since is proof.
    const unread = (id: number) => now.get(id)?.work === 'unchecked'
    const marked = (id: number) => now.get(id)?.track.status === 'imported'
    const proven = ready.some(({ id, track }) =>
      now.get(id)?.work === 'applied' || (unread(id) && marked(id) && track.status !== 'imported'))
    if (!proven) return ready.some(({ id }) => unread(id)) ? null : false
    tell(ready.map(({ id }) => id).filter((id) => now.get(id)?.work !== 'applied' && !(unread(id) && marked(id))))
    return true
  },
})
function tell(left: number[]) {
  lost.value = new Set(left)
  over.value = true // before the list is read again: it is no change of plan
  emit('written')
}
watch([busy, refused, lost], () => (writing.value = busy.value && !refused.value && !lost.value))

const byTag = computed(() => {
  const tags = new Map<string, number>()
  for (const { track } of plan.value.ready)
    for (const tag of tagsToAdd(track)) tags.set(tag, (tags.get(tag) ?? 0) + 1)
  return [...tags].sort((a, b) => b[1] - a[1])
})
const files = computed(() => plan.value.ready.filter(({ track }) => track.status === 'ready').length)
/** those that did not go come first: they are what is left to do */
const report = computed(() =>
  [...plan.value.ready].sort((a, b) => Number(lost.value?.has(b.id)) - Number(lost.value?.has(a.id))),
)
const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b)
const differences = computed(() => {
  if (!changed.value) return []
  const now = new Map(props.rows.map((row) => [row.id, row]))
  return plan.value.ready.flatMap(({ id, track: planned }) => {
    const { track, work } = now.get(id) ?? {}
    const why = !track || !work ? t('library.gone')
      : work !== 'ready' ? t(`work.${work}`)
      : !same([track.status, track.content_id, track.staging_file_path],
          [planned.status, planned.content_id, planned.staging_file_path]) ? t('apply.otherFile')
      : !same(tagsToAdd(track), tagsToAdd(planned)) ? t('library.otherTags')
      : ''
    return why ? [{ key: id, name: trackName(planned) || t('track.untitled'), why }] : []
  })
})
const playlists = (rows: LibraryRow[]) => {
  const names = [...new Set(rows.map((row) => row.track.source_id))].map(props.nameOf)
  return names.slice(0, 3).join(', ') + (names.length > 3 ? '…' : '')
}

// the button that was pressed goes away with what it was about: the keyboard
// stays in the panel, and Escape with it
const panel = useTemplateRef('panel')
watch(
  [plan, refused, lost],
  () => document.activeElement === document.body && panel.value?.$el.focus({ preventScroll: true }),
  { flush: 'post' },
)
</script>

<template>
  <SidePanel ref="panel" :title="t(lost ? 'library.report' : 'library.reviewTitle')" :busy="writing" @close="emit('close')">
    <template v-if="lost">
      <p v-if="plan.ready.length > lost.size" class="play" role="status">
        {{ t('library.applied', plan.ready.length - lost.size) }}
      </p>
      <p v-if="lost.size" class="cue" role="alert">{{ t('library.notApplied', lost.size) }}</p>
      <PlannedTracks v-slot="{ row }" :rows="report">
        <span class="what">
          {{ trackName(row.track) || t('track.untitled') }}
          <span class="effect dim">+ {{ tagsToAdd(row.track).join(', ') }}</span>
        </span>
        <span :class="lost.has(row.id) ? 'cue' : 'dim'">{{ t(lost.has(row.id) ? 'library.out' : 'work.applied') }}</span>
      </PlannedTracks>
    </template>

    <RefusedPlan
      v-else-if="changed"
      :message="message"
      :differences="differences"
      :lost="refused === 'lost'"
      :busy="busy"
      @again="review"
    />

    <p v-else-if="!plan.ready.length" class="cue" role="status">{{ t('apply.nothing') }}</p>
    <template v-else>
      <ul class="tags">
        <li v-for="[tag, n] in byTag" :key="tag">{{ t('library.applyTag', { n, tag }, n) }}</li>
      </ul>
      <p v-if="files">{{ t('library.applyFiles', files) }}</p>
      <p v-if="plan.hidden" class="cue">{{ t('next.hidden', plan.hidden) }}</p>
      <PlannedTracks v-slot="{ row }" :rows="plan.ready">
        <span class="what">
          {{ trackName(row.track) || t('track.untitled') }}
          <span class="effect dim">+ {{ tagsToAdd(row.track).join(', ') }}</span>
        </span>
      </PlannedTracks>
    </template>

    <div v-if="!changed && (plan.out.length || unread.length)" class="out">
      <p>{{ t('apply.left') }}</p>
      <p v-for="group of plan.out" :key="group.work" class="cue">
        {{ t(group.work === 'ready' ? 'library.notPicked' : `work.count.${group.work}`, group.rows.length) }}
        <span class="dim">· {{ playlists(group.rows) }}</span>
      </p>
      <p v-if="unread.length" class="cue">
        {{ t('library.unread') }} <span class="dim">· {{ unread.join(', ') }}</span>
      </p>
    </div>
    <p v-if="!lost && !changed && plan.ready.length" class="dim">{{ t('library.unchanged') }} {{ t('apply.backup') }}</p>
    <p v-if="error" class="field-error" role="alert">{{ error }}</p>

    <template v-if="lost || (!changed && plan.ready.length)" #foot>
      <button v-if="lost" class="btn-secondary" @click="emit('close')">{{ t('common.close') }}</button>
      <button
        v-else
        class="btn-primary"
        :disabled="!armed || busy || status.rbOpen || status.recoveryPending"
        @click="armed && apply()"
      >
        {{ t(status.rbOpen ? 'status.closeToApply' : busy ? 'apply.busy' : 'library.confirm', plan.ready.length) }}
      </button>
    </template>
  </SidePanel>
</template>

<style scoped>
.tags {
  margin: 0;
  padding: 0;
  color: var(--text);
  font-weight: 600;
  list-style: none;
}
</style>

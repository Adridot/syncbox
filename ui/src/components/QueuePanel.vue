<script setup lang="ts">
// The downloads: those of the event first, the others one click away. It shows
// the queue of the engine and starts nothing by itself.
import { computed, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'

import { type AcquisitionJob, acquisitionError, otherJobs, stateOf } from '../lib/acquisition'
import type { EventRow } from '../lib/eventWork'
import { stateLabel } from '../lib/tracks'
import { useVirtualRows } from '../lib/virtualRows'
import { downloadKey, useDownloadsStore } from '../stores/downloads'
import { useStatusStore } from '../stores/status'
import Icon from './Icon.vue'
import SidePanel from './SidePanel.vue'
import PreviewSleeve from './PreviewSleeve.vue'
import TrackStatus from './TrackStatus.vue'

const props = defineProps<{
  eventId: number
  /** the downloads of this event */
  rows: EventRow[]
  /** a comparison was left to come here */
  back: boolean
}>()
const emit = defineEmits<{
  close: []
  open: [row: EventRow]
  retry: [rows: EventRow[]]
  select: [eventId: number]
}>()
const { t } = useI18n()
const downloads = useDownloadsStore()
const status = useStatusStore()
onMounted(downloads.resume)

const stateFor = (row: EventRow) => downloads.states[downloadKey('event', row.id)]
const done = computed(() => props.rows.filter((row) => row.track.status === 'ready').length)
const failed = computed(() => props.rows.filter((row) => row.work === 'failed'))
const others = computed(() => otherJobs(Object.values(downloads.jobs), props.eventId))
/** built once unfolded: another event can have thousands of them */
const unfolded = ref(false)
// a whole set can be downloading: only the rows in view are drawn
const body = ref<HTMLElement | null>(null)
const { rowItems, totalSize, measure, rowStyle } = useVirtualRows(() => props.rows, body)
const labelOf = (job: AcquisitionJob) =>
  stateLabel(stateOf(job).phase === 'failed' ? 'acquisition_failed' : 'ready', stateOf(job))
const reasonFor = (row: EventRow) =>
  row.track.status === 'ready' || row.work === 'busy' ? '' : acquisitionError(stateFor(row)?.error)
</script>

<template>
  <SidePanel :title="t('queue.title')" @close="emit('close')">
    <h2 v-if="rows.length" role="status">{{ t('queue.done', { done, n: rows.length }, rows.length) }}</h2>
    <p v-else class="dim">{{ t('queue.none') }}</p>
    <ul v-if="rows.length" ref="body" class="v-rows" :style="{ height: `${totalSize}px` }">
      <li
        v-for="{ item, row } in rowItems"
        :key="row.id"
        :ref="measure"
        :data-index="item.index"
        :aria-setsize="rows.length"
        :aria-posinset="item.index + 1"
        :style="rowStyle(item)"
      >
        <div class="queued-track">
          <PreviewSleeve :track="row.track" />
          <button class="job" @click="emit('open', row)">
            <span class="names">
              <b class="cut">{{ row.track.title || t('track.untitled') }}</b>
              <span class="cut dim">{{ row.track.artist }}</span>
            </span>
            <span v-if="row.track.status === 'ready'" class="state play">
              <Icon name="check" />{{ stateLabel('ready', stateFor(row)) }}
            </span>
            <TrackStatus
              v-else
              class="state"
              :work="row.work === 'busy' ? 'busy' : 'failed'"
              :status="row.track.status"
              :download="stateFor(row)"
            />
          </button>
        </div>
        <p v-if="reasonFor(row)" class="reason">{{ reasonFor(row) }}</p>
      </li>
    </ul>
    <p v-if="status.recoveryPending" class="cue">{{ t('queue.paused') }}</p>
    <p v-if="failed.length && done" class="dim">{{ t('queue.kept') }}</p>

    <details v-if="others.length" @toggle="unfolded = ($event.target as HTMLDetailsElement).open">
      <summary>{{ t('queue.others', others.length) }}</summary>
      <ul v-if="unfolded">
        <li v-for="job in others" :key="job.id">
          <component
            :is="job.scope === 'event' ? 'button' : 'router-link'"
            class="job"
            v-bind="job.scope === 'event' ? {} : { to: `/${job.scope}` }"
            @click="job.scope === 'event' && job.event_id && emit('select', job.event_id)"
          >
            <span class="names">
              <b class="cut">{{ job.title || t('track.untitled') }}</b>
              <span class="cut dim">{{ job.scope === 'event' ? job.event_name : t(`nav.${job.scope}`) }}</span>
            </span>
            <span class="state">{{ labelOf(job) }}</span>
          </component>
        </li>
      </ul>
    </details>

    <template v-if="failed.length || back" #foot>
      <button
        v-if="failed.length"
        class="btn-primary"
        :disabled="status.recoveryPending"
        @click="emit('retry', failed)"
      >
        {{ t('next.failed', { n: failed.length, title: failed[0].track.title || t('track.untitled') }, failed.length) }}
      </button>
      <button v-if="back" :class="failed.length ? 'btn-secondary' : 'btn-primary'" @click="emit('close')">
        {{ t('queue.back') }}
      </button>
    </template>
  </SidePanel>
</template>

<style scoped>
h2 {
  font-size: 18px;
}
ul {
  margin: 0;
  padding: 0;
  list-style: none;
}
li {
  border-bottom: 1px solid var(--line);
}
.v-rows > li {
  position: absolute;
  inset: 0 0 auto;
}
.queued-track {
  display: flex;
  align-items: center;
  gap: 6px;
}
.queued-track .job {
  min-width: 0;
  flex: 1;
}
.job {
  display: flex;
  align-items: center;
  gap: 10px;
  width: 100%;
  min-height: 48px;
  padding: 6px 4px;
  border: 0;
  border-radius: var(--radius);
  background: none;
  color: inherit;
  text-align: left;
  text-decoration: none;
  cursor: pointer;
}
.job:hover {
  background: var(--bg-high);
}
.names {
  flex: 1;
  min-width: 0;
}
.names > * {
  display: block;
}
.state {
  display: flex;
  flex: none;
  align-items: center;
  gap: 6px;
  max-width: 55%;
}
.reason {
  padding: 0 4px 8px;
}
summary {
  color: var(--text-soft);
  cursor: pointer;
}
</style>

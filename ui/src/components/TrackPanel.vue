<script setup lang="ts">
// One track of an event: where it stands, and what can be done with it. Every
// action a row used to carry is here, one click or Return away.
import { useI18n } from 'vue-i18n'

import type { MissingEntry } from '../api/types'
import type { AcquisitionState } from '../lib/acquisition'
import type { EventRow } from '../lib/eventWork'
import { formatDuration, stateLabel } from '../lib/tracks'
import { openExternal } from '../shell'
import { useStatusStore } from '../stores/status'
import FindActions from './FindActions.vue'
import SidePanel from './SidePanel.vue'
import TrackStatus from './TrackStatus.vue'
import TrackSleeve from './TrackSleeve.vue'

defineProps<{
  row: EventRow
  lead: MissingEntry
  download?: AcquisitionState
  note: string
  /** how many tracks the next apply writes, this one included */
  ready: number
  /** how many of them the filter or the search hides */
  hidden: number
}>()
const emit = defineEmits<{
  close: []
  changed: []
  review: []
  version: []
  keep: []
  restore: []
  remove: []
}>()
const { t } = useI18n()
const status = useStatusStore()
</script>

<template>
  <SidePanel :title="t('trackPanel.title')" @close="emit('close')">
    <div class="identity">
      <TrackSleeve :title="row.track.title" :artist="row.track.artist" />
      <div>
        <h2>{{ row.track.title || t('track.untitled') }}</h2>
        <p class="dim">{{ row.track.artist }}</p>
      </div>
    </div>
    <dl>
      <template v-if="row.n">
        <dt>{{ t('trackPanel.place') }}</dt>
        <dd>{{ row.n }}</dd>
      </template>
      <template v-if="row.track.duration_ms">
        <dt>{{ t('trackPanel.duration') }}</dt>
        <dd>{{ formatDuration(row.track.duration_ms) }}</dd>
      </template>
      <!-- elsewhere the state says it already -->
      <template v-if="row.work === 'ready'">
        <dt>{{ t('trackPanel.file') }}</dt>
        <dd>{{ stateLabel(row.track.status, download) }}</dd>
      </template>
      <template v-if="row.track.matched_version">
        <dt>{{ t('version.associated') }}</dt>
        <dd>
          {{ row.track.matched_version.title || t('track.untitled') }}
          <div class="dim">{{ row.track.matched_version.artist }}
            {{ formatDuration(row.track.matched_version.duration_ms) }}</div>
        </dd>
      </template>
      <dt>{{ t('trackPanel.state') }}</dt>
      <dd>
        <span v-if="row.work === 'applied'">{{ t('work.applied') }}</span>
        <TrackStatus
          v-else
          :work="row.work"
          :status="row.track.status"
          :download="download"
          :provider="lead.acquisition?.provider"
        />
      </dd>
    </dl>
    <p v-if="note" class="note">{{ note }}</p>
    <div v-if="['get', 'failed', 'find', 'busy'].includes(row.work)" class="find">
      <FindActions :entry="lead" accent @changed="emit('changed')" />
    </div>
    <button v-if="row.track.status === 'matched'" class="btn-secondary" @click="emit('version')">
      {{ t('events.otherVersion') }}
    </button>
    <div v-if="row.work !== 'ignored'" class="rest">
      <button
        v-if="row.track.source_url"
        class="link"
        @click="openExternal(row.track.source_url)"
      >
        {{ t('events.openSource') }}
      </button>
      <button class="link stop" :disabled="status.recoveryPending" @click="emit('remove')">
        {{ t('events.remove') }}
      </button>
    </div>
    <template v-if="(row.work === 'ready' && ready) || ['left', 'ignored'].includes(row.work)" #foot>
      <template v-if="row.work === 'ready'">
        <button class="btn-primary" @click="emit('review')">{{ t('next.ready', ready) }}</button>
        <span v-if="hidden" class="cue">{{ t('next.hidden', hidden) }}</span>
      </template>
      <button v-else-if="row.work === 'left'" class="btn-primary" :disabled="status.recoveryPending" @click="emit('keep')">
        {{ t('events.keep') }}
      </button>
      <button v-else class="btn-primary" :disabled="status.recoveryPending" @click="emit('restore')">
        {{ t('events.restore') }}
      </button>
    </template>
  </SidePanel>
</template>

<style scoped>
.identity {
  display: flex;
  align-items: center;
  gap: 10px;
}
.identity .sleeve {
  width: 40px;
  height: 40px;
}
.identity h2 {
  font-size: 18px;
}
dl {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr);
  margin: 0;
  border-top: 1px solid var(--line);
}
dt,
dd {
  margin: 0;
  padding: 8px 0;
  border-bottom: 1px solid var(--line);
}
dt {
  color: var(--text-dim);
}
dd {
  padding-left: 14px;
  text-align: right;
}
.note {
  white-space: pre-line;
}
.find,
.rest {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 16px;
}
.find {
  gap: 6px;
}
.link.stop {
  color: var(--stop);
}
.btn-secondary {
  align-self: flex-start;
}
</style>

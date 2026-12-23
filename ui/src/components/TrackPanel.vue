<script setup lang="ts">
// One track of an event: where it stands, and what can be done with it. Every
// action a row used to carry is here, one click or Return away.
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'

import { api } from '../api/client'
import type { MissingEntry, TrackFacts } from '../api/types'
import type { AcquisitionState } from '../lib/acquisition'
import { explain } from '../lib/errors'
import type { EventRow } from '../lib/eventWork'
import { formatDuration } from '../lib/tracks'
import { openExternal } from '../shell'
import { useStatusStore } from '../stores/status'
import FindActions from './FindActions.vue'
import SidePanel from './SidePanel.vue'
import TrackStatus from './TrackStatus.vue'
import TrackSleeve from './TrackSleeve.vue'

const props = defineProps<{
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

/** Checked when the panel opens and after each change; null = not known yet,
    or it could not be checked. Nothing here is guessed from the state. */
const facts = ref<TrackFacts | null>(null)
watch(
  () => [props.row.track.status, props.row.track.content_id, props.row.track.staging_file_path].join(),
  async (_now, _before, onCleanup) => {
    let stale = false
    onCleanup(() => (stale = true))
    facts.value = null
    const { event_id, id } = props.row.track
    const found = await api
      .get<TrackFacts>(`/api/events/${event_id}/tracks/${id}/facts`)
      .catch(() => null)
    if (!stale) facts.value = found
  },
  { immediate: true },
)
const said = (fact?: boolean | null) => fact ?? 'unknown'
/** a file has to be found or downloaded for it */
const toFind = computed(() => ['get', 'failed', 'find', 'busy'].includes(props.row.work))
const noFile = computed(() => toFind.value || props.row.work === 'choose')
/** '' = marked as missing: the way back, until it is written to Rekordbox */
const canChoose = computed(
  () =>
    props.row.track.status === 'matched' ||
    (props.row.track.chosen_content_id === '' && (noFile.value || props.row.work === 'ready')),
)
const source = computed(() => {
  const { source_provider, spotify_track_id, adopted, origin } = props.row.track
  if (source_provider && source_provider !== 'spotify')
    return t('trackPanel.exact', {
      site: { deezer: 'Deezer', youtube: 'YouTube', soundcloud: 'SoundCloud' }[source_provider],
    })
  if (spotify_track_id) return 'Spotify'
  if (adopted) return t('trackPanel.dropped')
  // disconnecting Spotify leaves the track without its address
  return t(origin === 'playlist' ? 'trackPanel.playlist' : 'trackPanel.unknown')
})
const version = computed(() => props.row.track.matched_version ?? facts.value?.version)
/** Something the settings solve, not the track. */
const setup = computed(() => {
  const { available, reason } = props.lead.acquisition ?? {}
  if (available || !reason || reason === 'missing_isrc') return ''
  return reason === 'disabled' ? t('trackPanel.deezerOff') : (explain(reason) ?? reason)
})
</script>

<template>
  <SidePanel :title="t('trackPanel.title')" @close="emit('close')">
    <div class="identity">
      <TrackSleeve :title="row.track.title" :artist="row.track.artist" :cover="row.track.cover_url" />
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
      <dt>{{ t('trackPanel.source') }}</dt>
      <dd>{{ source }}</dd>
      <!-- each on its own: one never stands for another -->
      <dt>{{ t('trackPanel.file') }}</dt>
      <dd>{{ t(noFile ? 'trackPanel.notHere' : `trackPanel.files.${said(facts?.file)}`) }}</dd>
      <template v-if="facts?.entry === false">
        <dt>Rekordbox</dt>
        <dd class="cue">{{ t('trackPanel.gone') }}</dd>
      </template>
      <template v-else-if="row.track.content_id && !noFile">
        <dt>{{ t('version.associated') }}</dt>
        <dd v-if="version">
          {{ version.title || t('track.untitled') }}
          <div class="dim">{{ version.artist }} {{ formatDuration(version.duration_ms) }}</div>
        </dd>
        <dd v-else>{{ t('trackPanel.unknown') }}</dd>
        <dt>{{ t('trackPanel.analysis') }}</dt>
        <dd>{{ t(`analysis.${said(facts?.analysed)}`) }}</dd>
      </template>
      <template v-if="row.work === 'applied' && facts?.entry !== false">
        <dt>Rekordbox</dt>
        <dd>{{ t(`trackPanel.applied.${said(facts?.tagged)}`) }}</dd>
      </template>
      <template v-if="row.work === 'unknown'">
        <dt>Rekordbox</dt>
        <dd class="cue">{{ t('trackPanel.applied.unknown') }}</dd>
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
    <p v-if="setup && toFind" class="note">
      {{ setup }} <router-link class="link" to="/settings/accounts">{{ t('addTracks.settings') }}</router-link>
    </p>
    <div v-if="toFind" class="find">
      <FindActions :entry="lead" accent @changed="emit('changed')" />
    </div>
    <button v-if="canChoose" class="btn-secondary" @click="emit('version')">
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
    <template v-if="(row.work === 'ready' && ready) || ['left', 'ignored', 'unknown'].includes(row.work)" #foot>
      <template v-if="row.work === 'ready'">
        <button class="btn-primary" @click="emit('review')">{{ t('next.ready', ready) }}</button>
        <span v-if="hidden" class="cue">{{ t('next.hidden', hidden) }}</span>
      </template>
      <button v-else-if="row.work === 'unknown'" class="btn-primary" @click="status.diagnosing = true">
        {{ t('recovery.open') }}
      </button>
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

<script setup lang="ts">
// One followed track: what Rekordbox has on it, what Syncbox would add, and
// what can be done with it.
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

import type { MissingEntry } from '../api/types'
import type { AcquisitionState } from '../lib/acquisition'
import { libraryStatus } from '../lib/groups'
import { type Doubt, type LibraryRow, doubtText, tagsToAdd } from '../lib/libraryWork'
import { formatDuration } from '../lib/tracks'
import { useStatusStore } from '../stores/status'
import FindActions from './FindActions.vue'
import SidePanel from './SidePanel.vue'
import PreviewSleeve from './PreviewSleeve.vue'
import TrackStatus from './TrackStatus.vue'

const props = defineProps<{
  row: LibraryRow
  /** the name of its playlist */
  source: string
  lead: MissingEntry
  download?: AcquisitionState
  note: string
  /** why its tag is not added; the playlist is where to settle it */
  doubt?: Doubt
  /** its playlist is the one on screen: the question is there already */
  opened: boolean
}>()
const emit = defineEmits<{
  close: []
  changed: []
  review: []
  version: []
  tags: []
  playlist: []
  ignore: []
  restore: []
}>()
const { t } = useI18n()
const status = useStatusStore()

const toFind = computed(() => ['get', 'failed', 'find', 'busy'].includes(props.row.work))
const known = computed(() => props.row.track.tag_status === 'checked')
const added = computed(() => (['ready', 'suspect'].includes(props.row.work) ? tagsToAdd(props.row.track) : []))
/** gone from the playlist, or set aside: nothing is planned for it */
const out = computed(() => ['left', 'ignored'].includes(props.row.work))
</script>

<template>
  <SidePanel :title="t('trackPanel.title')" @close="emit('close')">
    <div class="identity">
      <PreviewSleeve :track="row.track" />
      <div>
        <h2>{{ row.track.title || t('track.untitled') }}</h2>
        <p class="dim">{{ row.track.artist }}</p>
      </div>
    </div>
    <dl class="facts">
      <dt>{{ t('library.playlist') }}</dt>
      <dd>{{ source }}</dd>
      <template v-if="row.track.duration_ms">
        <dt>{{ t('trackPanel.duration') }}</dt>
        <dd>{{ formatDuration(row.track.duration_ms) }}</dd>
      </template>
      <template v-if="row.track.matched_version">
        <dt>{{ t('version.associated') }}</dt>
        <dd>
          {{ row.track.matched_version.title || t('track.untitled') }}
          <div class="dim">{{ row.track.matched_version.artist }} {{ formatDuration(row.track.matched_version.duration_ms) }}</div>
        </dd>
      </template>
      <template v-if="known">
        <dt>{{ t('library.currentTags') }}</dt>
        <dd>{{ row.track.current_tags.join(', ') || t('library.noTag') }}</dd>
      </template>
      <template v-if="added.length">
        <dt>{{ t(row.work === 'suspect' ? 'library.notAdded' : 'tags.toAdd') }}</dt>
        <dd :class="row.work === 'suspect' ? 'cue' : 'play'">{{ added.join(', ') }}</dd>
      </template>
      <dt>{{ t('trackPanel.state') }}</dt>
      <dd>
        <span v-if="row.work === 'applied'">{{ t('work.applied') }}</span>
        <TrackStatus
          v-else
          :work="row.work"
          :status="libraryStatus(row.track)"
          :download="download"
          :provider="lead.acquisition?.provider"
        />
      </dd>
    </dl>
    <p v-if="note" class="note">{{ note }}</p>
    <template v-if="doubt && !opened">
      <p>{{ doubtText(doubt) }}</p>
      <button class="btn-secondary" @click="emit('playlist')">{{ t('library.openPlaylist', { name: source }) }}</button>
    </template>
    <div v-if="toFind" class="do">
      <FindActions :entry="lead" accent @changed="emit('changed')" />
    </div>
    <div v-if="!out && row.work !== 'unknown'" class="do">
      <button v-if="toFind || row.track.status === 'matched'" class="btn-secondary" :disabled="status.recoveryPending" @click="emit('version')">
        {{ t(toFind ? 'library.inCollection' : 'events.otherVersion') }}
      </button>
      <button class="btn-secondary" :disabled="status.recoveryPending" @click="emit('tags')">{{ t('tags.edit') }}</button>
    </div>
    <button v-if="!out && !['busy', 'unknown'].includes(row.work)" class="link" :disabled="status.recoveryPending" @click="emit('ignore')">
      {{ t('library.ignore') }}
    </button>
    <template v-if="['ready', 'choose', 'ignored', 'unknown'].includes(row.work)" #foot>
      <button v-if="row.work === 'ready'" class="btn-primary" :disabled="status.recoveryPending" @click="emit('review')">
        {{ t('library.review', 1) }}
      </button>
      <button v-else-if="row.work === 'choose'" class="btn-primary" :disabled="status.recoveryPending" @click="emit('version')">
        {{ t('events.choose') }}
      </button>
      <button v-else-if="row.work === 'unknown'" class="btn-primary" @click="status.diagnosing = true">
        {{ t('recovery.open') }}
      </button>
      <button v-else class="btn-primary" :disabled="status.recoveryPending" @click="emit('restore')">{{ t('events.restore') }}</button>
    </template>
  </SidePanel>
</template>

<style scoped>
.note {
  white-space: pre-line;
}
.do {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}
.btn-secondary,
.link {
  align-self: flex-start;
}
</style>

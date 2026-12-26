<script setup lang="ts">
// Rekordbox entries whose audio file is gone: find it, get it again, or take
// the entry out.
import { computed, onActivated, onDeactivated, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'

import { api } from '../../api/client'
import type { MissingEntry, Unreachable } from '../../api/types'
import DownloadAll from '../../components/DownloadAll.vue'
import FindActions from '../../components/FindActions.vue'
import type { Notice } from '../../components/NoticeBar.vue'
import TrackTitle from '../../components/TrackTitle.vue'
import { acquisitionError } from '../../lib/acquisition'
import { useCheck, whereIs } from '../../lib/check'
import { fileName, trackName } from '../../lib/tracks'
import { useVirtualRows } from '../../lib/virtualRows'
import { downloadKey, useDownloadsStore } from '../../stores/downloads'
import CheckFrame from './CheckFrame.vue'
import RemoveModal from './RemoveModal.vue'

const emit = defineEmits<{ changed: [] }>()
const { t, locale } = useI18n()
const downloads = useDownloadsStore()
const check = useCheck<{ entries: MissingEntry[] }>('/api/missing/collection', () => emit('changed'))
/** what is out of reach is not lost: it comes last */
const entries = computed(() =>
  check.data && [...check.data.entries].sort((a, b) => Number(!!a.unreachable) - Number(!!b.unreachable)),
)
const downloadable = computed(() => entries.value?.some((entry) => entry.acquisition?.available))
const away = computed(() => entries.value?.flatMap((entry) => entry.unreachable ?? []) ?? [])
/** what to do about them, one sentence for each cause */
const causes = computed(() => {
  const named = (reason: Unreachable['reason']) =>
    [...new Set(away.value.filter((one) => one.reason === reason).map(({ name }) => name))]
  const drives = named('drive_unplugged')
  const [folder] = named('storage_unavailable')
  const unread = away.value.filter(({ reason }) => reason === 'file_unreadable').length
  return [
    drives.length && t('collection.missing.unplugged', { drives: new Intl.ListFormat(locale.value).format(drives) }, drives.length),
    folder && t('collection.missing.noFolder', { folder }),
    unread && t('collection.missing.unreadable', unread),
  ].filter(Boolean)
})
const removing = ref<MissingEntry | null>(null)

let shown = true
let reading = false
let again = false
/** One reading at a time, and one more if something ended meanwhile: each looks
    for files that could replace the missing ones. */
async function reload() {
  if (reading) return void (again = true)
  reading = true
  do {
    again = false
    await check.load()
  } while (again && shown)
  reading = false
  emit('changed')
}
onActivated(() => (shown = true))
onDeactivated(() => (shown = false))
function onOutcome(notice: Notice | null) {
  check.notice = notice
  if (notice?.tone === 'error') void reload() // a drive that went away refuses the batch
}
function relinked(entry: MissingEntry) {
  check.notice = { tone: 'success', text: t('collection.missing.relinked', { track: trackName(entry) }) }
  void reload()
}
// a downloaded file is put in place by the engine. Away from here, coming back
// reads the list again anyway.
watch(() => downloads.finished, () => shown && void reload())

const error = (entry: MissingEntry) =>
  acquisitionError(downloads.states[downloadKey('collection', entry.id)]?.error)
const remove = (entry: MissingEntry) =>
  check.run(async () => {
    await api.post(`/api/missing/collection/${entry.id}/remove`)
    return t('collection.removed', { track: trackName(entry) })
  })

const body = ref<HTMLElement | null>(null)
const { rowItems, totalSize, measure, rowStyle } = useVirtualRows(() => entries.value ?? [], body)
</script>

<template>
  <CheckFrame name="missing" :check="check" :count="entries?.length ?? null">
    <template #actions>
      <DownloadAll :entries="entries ?? []" @outcome="onOutcome" />
    </template>
    <div v-if="causes.length" class="hint" role="status">
      <span class="cue">{{ causes.join(' ') }}</span>
      <button
        class="btn-secondary"
        @click="check.again(() => (away.length ? t('collection.stillAway', away.length) : ''))"
      >
        {{ t(check.checking ? 'recovery.checking' : 'recovery.check') }}
      </button>
    </div>
    <div class="table-body" :class="{ downloadable }">
      <div class="table-head">
        <span class="title-heading">{{ t('events.column.title') }}</span>
        <span class="artist">{{ t('events.column.artist') }}</span>
        <span>{{ t('trackPanel.file') }}</span>
      </div>
      <div ref="body" class="v-rows" :style="{ height: `${totalSize}px` }">
        <div
          v-for="{ item, row } in rowItems"
          :key="row.id"
          :ref="measure"
          class="row"
          :data-index="item.index"
          :style="rowStyle(item)"
        >
          <TrackTitle :track="row" :unnamed="t('track.untitled')" />
          <span class="artist cut dim" :title="row.artist ?? ''">{{ row.artist }}</span>
          <span class="cut dim" :title="row.file_path ?? ''">{{ fileName(row.file_path) }}</span>
          <span class="row-actions">
            <FindActions :entry="row" @changed="relinked(row)">
              <hr v-if="!row.unreachable" />
              <button v-if="!row.unreachable" class="danger" role="menuitem" @click="removing = row">
                {{ t('collection.remove') }}
              </button>
            </FindActions>
          </span>
          <span v-if="error(row) || row.unreachable" class="row-note">
            {{ whereIs(row) || error(row) }}
          </span>
        </div>
      </div>
    </div>
    <RemoveModal
      v-if="removing"
      :track="removing"
      :body="t('collection.missing.removeBody')"
      @close="removing = null"
      @confirm="remove"
    />
  </CheckFrame>
</template>

<style scoped>
.hint {
  padding-top: 10px;
}
.table-body {
  --actions: 132px;
}
.downloadable {
  --actions: 240px;
}
.table-head,
.row {
  grid-template-columns: minmax(0, 4fr) minmax(0, 2fr) minmax(0, 4fr) var(--actions);
}
.row-note {
  padding-left: var(--track-indent);
  margin-top: 0;
}
@container (max-width: 670px) {
  .table-head,
  .row {
    grid-template-columns: minmax(0, 1.5fr) minmax(0, 1fr) var(--actions);
  }
}
</style>

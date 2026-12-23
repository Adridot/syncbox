<script setup lang="ts">
// Rekordbox entries whose audio file is gone: find it, get it again, or take
// the entry out.
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'

import { api } from '../../api/client'
import type { MissingEntry } from '../../api/types'
import DownloadAll from '../../components/DownloadAll.vue'
import FindActions from '../../components/FindActions.vue'
import { acquisitionError } from '../../lib/acquisition'
import { useCheck } from '../../lib/check'
import { fileName, trackName } from '../../lib/tracks'
import { useVirtualRows } from '../../lib/virtualRows'
import { downloadKey, useDownloadsStore } from '../../stores/downloads'
import CheckFrame from './CheckFrame.vue'
import RemoveModal from './RemoveModal.vue'

const emit = defineEmits<{ changed: [] }>()
const { t, locale } = useI18n()
const downloads = useDownloadsStore()
const check = useCheck<{ entries: MissingEntry[] }>('/api/missing/collection', () => emit('changed'))
/** what is on an unplugged drive is not lost: it comes last */
const entries = computed(() =>
  check.data && [...check.data.entries].sort((a, b) => Number(!!a.drive) - Number(!!b.drive)),
)
const drives = computed(() => [...new Set(entries.value?.flatMap((entry) => entry.drive ?? []))])
const removing = ref<MissingEntry | null>(null)

const checking = ref(false)
async function reload() {
  checking.value = true
  await check.load()
  checking.value = false
  emit('changed')
}
function relinked(entry: MissingEntry) {
  check.notice = { tone: 'success', text: t('collection.missing.relinked', { track: trackName(entry) }) }
  void reload()
}
// a downloaded file is put in place by the engine
watch(() => downloads.finished, reload)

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
      <DownloadAll :entries="entries ?? []" @outcome="check.notice = $event" />
    </template>
    <div v-if="drives.length" class="hint" role="status">
      <span class="cue">
        {{ t('collection.missing.unplugged', { drives: new Intl.ListFormat(locale).format(drives) }, drives.length) }}
      </span>
      <button class="btn-secondary" :disabled="checking" @click="reload">{{ t('recovery.check') }}</button>
    </div>
    <div class="table-body">
      <div ref="body" class="v-rows" :style="{ height: `${totalSize}px` }">
        <div
          v-for="{ item, row } in rowItems"
          :key="row.id"
          :ref="measure"
          class="row"
          :data-index="item.index"
          :style="rowStyle(item)"
        >
          <span class="cut" :title="row.title ?? ''">{{ row.title || t('track.untitled') }}</span>
          <span class="cut soft" :title="row.artist ?? ''">{{ row.artist }}</span>
          <span class="cut dim" :title="row.file_path ?? ''">{{ fileName(row.file_path) }}</span>
          <span class="row-actions">
            <FindActions :entry="row" @changed="relinked(row)">
              <hr v-if="!row.drive" />
              <button v-if="!row.drive" class="danger" role="menuitem" @click="removing = row">
                {{ t('collection.remove') }}
              </button>
            </FindActions>
          </span>
          <span v-if="error(row) || row.drive" class="row-note">
            {{ row.drive ? t('collection.onDrive', { drive: row.drive }) : error(row) }}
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
.row {
  grid-template-columns: minmax(0, 4fr) minmax(0, 2fr) minmax(0, 4fr) minmax(32px, auto);
}
</style>

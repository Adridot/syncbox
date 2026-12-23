<script setup lang="ts">
// Every missing track of a list, in one batch.
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

import type { MissingEntry } from '../api/types'
import { isDownloading } from '../lib/tracks'
import { downloadItem, downloadKey, useDownloadsStore } from '../stores/downloads'
import type { Notice } from './NoticeBar.vue'

const props = defineProps<{ entries: MissingEntry[] }>()
const emit = defineEmits<{ outcome: [notice: Notice | null] }>()
const { t } = useI18n()
const downloads = useDownloadsStore()

const waiting = computed(() =>
  props.entries.filter(
    (entry) =>
      entry.acquisition?.available &&
      !isDownloading(downloads.states[downloadKey(entry.scope, entry.id)]),
  ),
)
async function run() {
  emit('outcome', null)
  const { ok, failed, refused } = await downloads.run(waiting.value.map((entry) => downloadItem(entry)))
  if (failed) emit('outcome', { tone: 'error', text: refused ?? t('find.failed', { ok, failed }) })
  else if (ok) emit('outcome', { tone: 'success', text: t('find.downloaded', ok) })
}
</script>

<template>
  <button v-if="waiting.length" class="btn-secondary" @click="run">
    {{ t('find.downloadAll', waiting.length) }}
  </button>
</template>

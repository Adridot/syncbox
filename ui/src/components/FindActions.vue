<script setup lang="ts">
// The ways to get a track you do not have: download it, buy it, or point at a
// file of your own. The same buttons wherever a track is missing.
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'

import type { MissingEntry } from '../api/types'
import { isDownloading } from '../lib/tracks'
import { openExternal } from '../shell'
import { downloadItem, downloadKey, useDownloadsStore } from '../stores/downloads'
import { useStatusStore } from '../stores/status'
import DeezerSearchModal from './DeezerSearchModal.vue'
import MenuButton from './MenuButton.vue'
import UseFileModal from './UseFileModal.vue'

const props = defineProps<{
  entry: MissingEntry
  /** the download is the one thing to do here */
  accent?: boolean
}>()
const emit = defineEmits<{ changed: [] }>()
const { t } = useI18n()
const downloads = useDownloadsStore()
const status = useStatusStore()

const dialog = ref<'file' | 'deezer' | null>(null)
const busy = computed(() =>
  isDownloading(downloads.states[downloadKey(props.entry.scope, props.entry.id)]),
)
// a link names one exact recording: it is never swapped for a search result
const searchable = computed(
  () =>
    !['deezer', 'youtube', 'soundcloud'].includes(props.entry.source_provider ?? '') &&
    (props.entry.acquisition?.available || props.entry.acquisition?.reason === 'missing_isrc'),
)

// the row itself tells how it went: no message to dismiss
function download(deezerTrackId?: number) {
  dialog.value = null
  void downloads.run([downloadItem(props.entry, deezerTrackId)])
}
function onFileChosen() {
  dialog.value = null
  emit('changed')
}
</script>

<template>
  <button
    v-if="entry.acquisition?.available && !busy"
    :class="accent ? 'btn-primary' : 'btn-secondary'"
    :disabled="status.recoveryPending"
    @click="download()"
  >
    {{ t('find.download') }}
  </button>
  <!-- the shops open in the browser: Syncbox never contacts them -->
  <MenuButton v-if="entry.purchase_links.length && !busy" text :label="t('find.buy')">
    <button
      v-for="link in entry.purchase_links"
      :key="link.store"
      role="menuitem"
      @click="openExternal(link.url)"
    >
      {{ link.store }}
    </button>
  </MenuButton>
  <MenuButton :label="t('common.more')">
    <button role="menuitem" :disabled="status.recoveryPending" @click="dialog = 'file'">
      {{ t('find.useFile') }}
    </button>
    <button v-if="searchable" role="menuitem" :disabled="busy || status.recoveryPending" @click="dialog = 'deezer'">
      {{ t('find.searchDeezer') }}
    </button>
    <slot />
  </MenuButton>

  <UseFileModal
    v-if="dialog === 'file'"
    :entry="entry"
    @close="dialog = null"
    @chosen="onFileChosen"
  />
  <DeezerSearchModal
    v-if="dialog === 'deezer'"
    :track="entry"
    @close="dialog = null"
    @pick="download"
  />
</template>

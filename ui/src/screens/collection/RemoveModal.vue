<script setup lang="ts" generic="T extends { title: string | null; artist: string | null }">
// Taking an entry out of the collection: the audio file is never touched.
import { useI18n } from 'vue-i18n'

import ModalShell from '../../components/ModalShell.vue'
import { trackName } from '../../lib/tracks'
import { useStatusStore } from '../../stores/status'

defineProps<{ track: T; body: string }>()
const emit = defineEmits<{ close: []; confirm: [track: T] }>()
const { t } = useI18n()
const status = useStatusStore()
</script>

<template>
  <ModalShell :title="t('collection.removeTitle', { track: trackName(track) })" @close="emit('close')">
    <p>{{ body }}</p>
    <p>{{ t('apply.backup') }}</p>
    <template #foot>
      <button class="btn-secondary" @click="emit('close')">{{ t('common.cancel') }}</button>
      <button
        class="btn-danger"
        :disabled="status.rbOpen || status.recoveryPending"
        @click="(emit('close'), emit('confirm', track))"
      >
        {{ t(status.rbOpen ? 'status.closeFirst' : 'collection.removeConfirm') }}
      </button>
    </template>
  </ModalShell>
</template>

<script setup lang="ts">
// Two things the Rekordbox backup cannot undo: a file erased from a disk with
// no trash, and cue points when an audio file is replaced. The API client asks
// here before going on. Requests queue up; a consent is never remembered.
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'

import { type ApiErrorBody, setConsentBroker } from '../api/client'
import ModalShell from './ModalShell.vue'

const { t } = useI18n()
const queue = ref<Array<{ body: ApiErrorBody; resolve: (granted: boolean) => void }>>([])
const understood = ref(false)

onMounted(() =>
  setConsentBroker((body) => new Promise((resolve) => queue.value.push({ body, resolve }))),
)
onBeforeUnmount(() => setConsentBroker(null))

function settle(granted: boolean) {
  understood.value = false
  queue.value.shift()?.resolve(granted)
}
</script>

<template>
  <ModalShell
    v-if="queue[0]?.body.consent"
    :key="queue[0].body.path"
    :title="t(`consent.${queue[0].body.consent}.title`)"
    @close="settle(false)"
  >
    <p>{{ t(`consent.${queue[0].body.consent}.body`) }}</p>
    <div v-if="queue[0].body.path" class="path">{{ queue[0].body.path }}</div>
    <p>{{ t(`consent.${queue[0].body.consent}.safe`) }}</p>
    <label class="check">
      <input v-model="understood" type="checkbox" />
      {{ t(`consent.${queue[0].body.consent}.check`) }}
    </label>
    <template #foot>
      <button class="btn-secondary" @click="settle(false)">{{ t('common.cancel') }}</button>
      <button
        :class="queue[0].body.consent === 'permanent_delete' ? 'btn-danger' : 'btn-primary'"
        :disabled="!understood"
        @click="settle(true)"
      >
        {{ t(`consent.${queue[0].body.consent}.confirm`) }}
      </button>
    </template>
  </ModalShell>
</template>

<script setup lang="ts">
// Last look before writing to Rekordbox, first apply and later ones alike.
import { ref } from 'vue'
import { useI18n } from 'vue-i18n'

import { api } from '../api/client'
import type { EventSummary } from '../api/types'
import { describeError } from '../lib/errors'
import { type Counts, wasApplied } from '../lib/groups'
import { useStatusStore } from '../stores/status'
import ModalShell from './ModalShell.vue'

const props = defineProps<{ event: EventSummary; counts: Counts }>()
const emit = defineEmits<{ close: []; applied: [] }>()
const { t } = useI18n()
const status = useStatusStore()

const again = wasApplied(props.event)
const left = props.counts.find + props.counts.choose
const busy = ref(false)
const error = ref('')

async function apply() {
  busy.value = true
  error.value = ''
  try {
    await api.post(`/api/events/${props.event.id}/${again ? 'reapply' : 'apply'}`)
    emit('applied')
  } catch (cause) {
    error.value = describeError(cause)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <ModalShell :title="t('apply.title', { name: event.name })" :busy="busy" @close="emit('close')">
    <p>
      {{ t('apply.tracks', counts.ready) }}
      {{ t(again ? 'apply.playlistUpdated' : 'apply.playlistCreated', { name: event.name }) }}
    </p>
    <p v-if="left" class="cue">{{ t('apply.left', left) }}</p>
    <p>{{ t('apply.backup') }}</p>
    <p v-if="error" class="field-error" role="alert">{{ error }}</p>
    <template #foot>
      <button class="btn-secondary" :disabled="busy" @click="emit('close')">
        {{ t('common.cancel') }}
      </button>
      <button class="btn-play" :disabled="busy || status.rbOpen" @click="apply">
        {{ t(status.rbOpen ? 'status.closeToApply' : busy ? 'apply.busy' : 'apply.confirm') }}
      </button>
    </template>
  </ModalShell>
</template>

<script setup lang="ts">
// Going back to a backup. It starts with a full reading of the copy, which says
// what would change; the engine checks it all once more before it replaces
// anything, and saves what is there.
import { computed, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'

import { api, NetworkError } from '../../api/client'
import type { BackupCheck } from '../../api/types'
import BeforeAfter from '../../components/BeforeAfter.vue'
import ModalShell from '../../components/ModalShell.vue'
import { describeError } from '../../lib/errors'
import { useDoubleClickGuard } from '../../lib/reviewedWrite'
import { useStatusStore } from '../../stores/status'

const props = defineProps<{ name: string; day: string }>()
const emit = defineEmits<{ close: []; restored: [] }>()
const { t } = useI18n()
const status = useStatusStore()

const reading = ref(false)
const restoring = ref(false)
const busy = computed(() => reading.value || restoring.value)
const check = ref<BackupCheck | null>(null)
// the check ends with the button that goes back where the one that checks was
const armed = useDoubleClickGuard(() => check.value)
const error = ref('')
/** The answer to the restore was lost. `unsure`: Rekordbox was in that state
    already, so finding it there will not tell whether it happened. `unknown`:
    it was checked, and is in neither of the two states. */
const lost = ref<'open' | 'unsure' | 'unknown' | null>(null)
const unsent = ref(false)

const verified = computed(() => check.value?.verification === 'verified')

async function read() {
  reading.value = true
  error.value = ''
  try {
    const found = await api.get<BackupCheck>(`/api/doctor/backups/${props.name}/check`)
    // both databases are replaced together, or neither is
    if (lost.value && found.live) return emit('restored')
    if (lost.value && (!found.state || found.state !== check.value?.state)) {
      lost.value = 'unknown' // someone wrote to it since: nothing proves anything
      return
    }
    unsent.value = lost.value !== null
    lost.value = null
    check.value = found
  } catch (cause) {
    error.value = describeError(cause)
  } finally {
    reading.value = false
  }
}
onMounted(read)

async function restore() {
  if (busy.value || !armed.value || !check.value || !verified.value) return
  restoring.value = true
  error.value = ''
  unsent.value = false
  try {
    await api.post(`/api/doctor/backups/${props.name}/restore`)
    emit('restored')
  } catch (cause) {
    if (cause instanceof NetworkError) lost.value = check.value.live ? 'unsure' : 'open'
    else error.value = describeError(cause)
  } finally {
    restoring.value = false
  }
}
</script>

<template>
  <ModalShell :title="t('restore.title', { day })" :busy="restoring" @close="emit('close')">
    <!-- always there: a screen reader hears the check end -->
    <p role="status" :class="lost || (check && !verified) ? 'sr-only' : verified ? 'play' : ''">
      {{ lost ? '' : verified ? t('restore.checked') : reading ? t('restore.checking') : '' }}
    </p>
    <p v-if="lost" class="cue" role="alert">{{ t(`restore.lost.${lost}`) }}</p>
    <template v-else-if="check && verified">
      <p v-if="unsent" class="cue" role="alert">{{ t('restore.unsent') }}</p>
      <p>{{ t('restore.body') }}</p>
      <BeforeAfter :now="check.now ?? {}" :then="check.then ?? {}" />
      <p v-if="check.live">{{ t('restore.live') }}</p>
      <p v-else-if="check.changed != null">
        {{ check.changed ? t('restore.changed', check.changed) : t('restore.same') }}
      </p>
      <p>{{ t('restore.safe') }}</p>
    </template>
    <p v-else-if="check" class="stop" role="alert">{{ t(`restore.${check.verification}`) }}</p>
    <p v-if="error" class="field-error" role="alert">{{ error }}</p>
    <template #foot>
      <button class="btn-secondary" :disabled="restoring" @click="emit('close')">
        {{ t(verified && !lost ? 'common.cancel' : 'common.close') }}
      </button>
      <button v-if="lost === 'open' || !check" class="btn-primary" :disabled="busy" @click="read">
        {{ t(busy ? 'recovery.checking' : 'recovery.check') }}
      </button>
      <button
        v-else-if="!lost && verified"
        class="btn-play"
        :disabled="busy || !armed || status.rbOpen"
        @click="restore"
      >
        {{ t(status.rbOpen ? 'status.closeFirst' : busy ? 'apply.busy' : 'restore.confirm') }}
      </button>
    </template>
  </ModalShell>
</template>

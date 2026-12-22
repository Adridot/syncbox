<script setup lang="ts">
// The list describes the available files. The engine verifies their contents
// before publishing a restore.
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'

import { api } from '../../api/client'
import type { BackupInfo } from '../../api/types'
import ModalShell from '../../components/ModalShell.vue'
import NoticeBar, { type Notice } from '../../components/NoticeBar.vue'
import { capital, formatDay, formatTime } from '../../lib/dates'
import { describeError } from '../../lib/errors'
import { useRefreshOnReturn } from '../../lib/refresh'
import { formatSize } from '../../lib/tracks'
import { useSettingsStore } from '../../stores/settings'
import { useStatusStore } from '../../stores/status'

const { t, te } = useI18n()
const settings = useSettingsStore()
const status = useStatusStore()

const backups = ref<BackupInfo[] | null>(null)
const notice = ref<Notice | null>(null)
const restoring = ref<BackupInfo | null>(null)
const busy = ref(false)

const complain = (cause: unknown) => (notice.value = { tone: 'error', text: describeError(cause) })
const total = computed(() => (backups.value ?? []).reduce((sum, one) => sum + one.size_bytes, 0))

async function load() {
  await api
    .get<{ backups: BackupInfo[] }>('/api/doctor/backups')
    .then((list) => (backups.value = list.backups))
    .catch(complain)
}
useRefreshOnReturn(load)

/** The name carries the local time: rekordbox-db-20261222-011331 */
function when(backup: BackupInfo): string {
  const [, year, month, day, hours, minutes] =
    backup.name.match(/(\d{4})(\d\d)(\d\d)-(\d\d)(\d\d)/)?.map(Number) ?? []
  const date = new Date(year, month - 1, day, hours, minutes)
  return t('settings.dayAt', { day: formatDay(date), time: formatTime(date) })
}
const why = (backup: BackupInfo) =>
  t(`settings.reason.${te(`settings.reason.${backup.reason}`) ? backup.reason : 'other'}`)

async function keep(event: Event) {
  const last = (event.target as HTMLInputElement).valueAsNumber
  if (Number.isInteger(last)) await settings.update({ backup_retention: last }).catch(complain)
}
async function restore(backup: BackupInfo) {
  busy.value = true
  try {
    await api.post(`/api/doctor/backups/${backup.name}/restore`)
    notice.value = { tone: 'success', text: t('settings.restored', { day: when(backup) }) }
    await settings.load() // Syncbox went back too, its settings with it
  } catch (cause) {
    complain(cause)
  }
  restoring.value = null
  busy.value = false
  await load()
}
</script>

<template>
  <p class="soft">{{ t('settings.backupsHelp') }}</p>
  <div class="field">
    <label for="retention">{{ t('settings.keepLast') }}</label>
    <input
      id="retention"
      type="number"
      min="0"
      max="999"
      :value="settings.values?.backup_retention"
      aria-describedby="retention-help"
      @change="keep"
    />
    <span id="retention-help" class="field-help">{{ t('settings.keepHelp') }}</span>
  </div>
  <NoticeBar :notice="notice" @close="notice = null" />
  <template v-if="backups?.length">
    <h2>{{ t('settings.backupsTotal', { n: backups.length, size: formatSize(total) }, backups.length) }}</h2>
    <ul>
      <li v-for="backup in backups" :key="backup.name">
        <span class="cut">{{ capital(when(backup)) }}</span>
        <span class="cut soft">{{ why(backup) }}</span>
        <button
          v-if="backup.coherent && (backup.verification === 'unchecked' || backup.verification === 'verified')"
          class="btn-quiet"
          @click="restoring = backup"
        >
          {{ t(backup.verification === 'verified' ? 'settings.goBack' : 'settings.verifyAndRestore') }}
        </button>
        <span v-else class="dim">
          {{ t(backup.verification === 'invalid' ? 'settings.invalidBackup' : 'settings.backupUnavailable') }}
        </span>
      </li>
    </ul>
  </template>
  <p v-else-if="backups" class="soft">{{ t('settings.noBackup') }}</p>

  <ModalShell
    v-if="restoring"
    :title="t('settings.goBackTitle', { day: when(restoring) })"
    :busy="busy"
    @close="restoring = null"
  >
    <p>{{ t('settings.goBackBody') }}</p>
    <p>{{ t('settings.goBackSafe') }}</p>
    <template #foot>
      <button class="btn-secondary" :disabled="busy" @click="restoring = null">
        {{ t('common.cancel') }}
      </button>
      <button class="btn-play" :disabled="busy || status.rbOpen" @click="restore(restoring)">
        {{ t(status.rbOpen ? 'status.closeFirst' : busy ? 'apply.busy' : 'settings.goBackConfirm') }}
      </button>
    </template>
  </ModalShell>
</template>

<style scoped>
input {
  width: 72px;
}
.notice {
  margin: 0;
}
ul {
  margin: 0;
  padding: 0;
  list-style: none;
}
li {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1fr) auto;
  align-items: center;
  gap: 14px;
  min-height: var(--row);
  border-top: 1px solid var(--line);
}
</style>

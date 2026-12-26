<script setup lang="ts">
// The list only looks at the files, so it promises nothing of their contents:
// RestoreModal reads a copy in full before going back to it.
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'

import { ApiError, api } from '../../api/client'
import type { BackupInfo } from '../../api/types'
import NoticeBar, { type Notice } from '../../components/NoticeBar.vue'
import { capital, formatMoment } from '../../lib/dates'
import { describeError } from '../../lib/errors'
import { useRefreshOnReturn } from '../../lib/refresh'
import { formatSize } from '../../lib/tracks'
import { hasShell, revealInFolder } from '../../shell'
import { useDownloadsStore } from '../../stores/downloads'
import { usePlaceStore } from '../../stores/place'
import { useSettingsStore } from '../../stores/settings'
import { useStatusStore } from '../../stores/status'
import RestoreModal from './RestoreModal.vue'

const { t, te } = useI18n()
const settings = useSettingsStore()
const status = useStatusStore()
const place = usePlaceStore()
const downloads = useDownloadsStore()

const backups = ref<BackupInfo[] | null>(null)
const folder = ref('')
const notice = ref<Notice | null>(null)
/** why the list cannot be read: said beside what was done, never instead */
const unread = ref('')
const restoring = ref<BackupInfo | null>(null)

const complain = (cause: unknown) => (notice.value = { tone: 'error', text: describeError(cause) })
const total = computed(() => (backups.value ?? []).reduce((sum, one) => sum + one.size_bytes, 0))

async function load() {
  await api
    .get<{ folder: string; backups: BackupInfo[] }>('/api/doctor/backups')
    .then((list) => {
      backups.value = list.backups
      folder.value = list.folder
      unread.value = ''
    })
    .catch((cause: unknown) => {
      backups.value = null // out of reach: neither the last list nor "none"
      const away = cause instanceof ApiError && cause.message === 'storage_unavailable'
      unread.value = away ? t('settings.backupsAway') : describeError(cause)
    })
}
useRefreshOnReturn(load)
// the drive left, or is back
watch(() => status.unavailablePaths.includes('storage_root'), load)

/** The name carries the local time: rekordbox-db-20261222-011331 */
const STAMP = /(\d{4})(\d\d)(\d\d)-(\d\d)(\d\d)(\d\d)/
const minuteOf = ({ name }: BackupInfo) => name.match(STAMP)?.[0].slice(0, -2)
function when(backup: BackupInfo): string {
  const [, year, month, day, hours, minutes, seconds] = backup.name.match(STAMP)?.map(Number) ?? []
  const twin = backups.value?.some((one) => one.name !== backup.name && minuteOf(one) === minuteOf(backup))
  return formatMoment(new Date(year, month - 1, day, hours, minutes, seconds), twin)
}
const why = (backup: BackupInfo) =>
  t(`settings.reason.${te(`settings.reason.${backup.reason}`) ? backup.reason : 'other'}`)

/** What is known of its contents. Without the Syncbox database or a list of
    its files, nothing can be proven, now or later. */
const proofOf = ({ verification, coherent }: BackupInfo) =>
  verification === 'invalid' || coherent ? verification : 'unavailable'
const usable = (backup: BackupInfo) => ['unchecked', 'verified'].includes(proofOf(backup))
const TONES: Record<string, string> = { verified: 'play', invalid: 'stop', newer: 'cue' }

async function keep(event: Event) {
  const input = event.target as HTMLInputElement
  if (input.validity.valid && Number.isInteger(input.valueAsNumber))
    await settings.update({ backup_retention: input.valueAsNumber }).catch(complain)
  // empty, out of range or refused: the field shows what holds
  input.value = String(settings.values?.backup_retention ?? '')
}
function close() {
  restoring.value = null
  void load() // the full reading may have found something
}
async function onRestored(backup: BackupInfo) {
  place.afterRestore()
  void downloads.afterRestore()
  notice.value = { tone: 'success', text: t('restore.done', { day: when(backup) }) }
  close()
  // Syncbox went back too, its settings with it
  await Promise.all([settings.load(), status.refresh()]).catch(() => {})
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
  <p v-if="unread" class="field-error" role="alert">{{ unread }}</p>
  <template v-if="backups?.length">
    <h2>{{ t('settings.backupsTotal', { n: backups.length, size: formatSize(total) }, backups.length) }}</h2>
    <ul>
      <li v-for="backup in backups" :key="backup.name">
        <span>{{ capital(when(backup)) }}</span>
        <span class="soft">{{ why(backup) }}</span>
        <span :class="TONES[proofOf(backup)] ?? 'dim'">{{ t(`settings.proof.${proofOf(backup)}`) }}</span>
        <button v-if="usable(backup)" class="btn-quiet" :aria-label="`${t('settings.goBack')} ${when(backup)}`" @click="((notice = null), (restoring = backup))">
          {{ t('settings.goBack') }}
        </button>
      </li>
    </ul>
    <p v-if="backups.some((one) => !usable(one))" class="dim">{{ t('settings.unusable') }}</p>
    <div v-if="folder && hasShell()">
      <button class="btn-secondary" @click="revealInFolder(folder)">{{ t('settings.backupsFolder') }}</button>
    </div>
  </template>
  <p v-else-if="backups" class="soft">{{ t('settings.noBackup') }}</p>

  <RestoreModal
    v-if="restoring"
    :name="restoring.name"
    :day="when(restoring)"
    @close="close"
    @restored="onRestored(restoring)"
  />
</template>

<style scoped>
input {
  width: 72px;
}
.notice {
  margin: 0;
}
ul {
  display: grid; /* one set of columns for all the rows, as wide as their words */
  grid-template-columns: repeat(4, auto);
  column-gap: 14px;
  margin: 0;
  padding: 0;
  list-style: none;
}
li {
  display: grid;
  grid-column: 1 / -1;
  grid-template-columns: subgrid;
  align-items: center;
  min-height: var(--row);
  border-top: 1px solid var(--line);
}
</style>

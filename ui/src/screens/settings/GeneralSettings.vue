<script setup lang="ts">
import { ref } from 'vue'
import { useI18n } from 'vue-i18n'

import { api, ApiError, NetworkError } from '../../api/client'
import type { Holdings } from '../../api/types'
import BeforeAfter from '../../components/BeforeAfter.vue'
import LanguageSelect from '../../components/LanguageSelect.vue'
import ModalShell from '../../components/ModalShell.vue'
import NoticeBar, { type Notice } from '../../components/NoticeBar.vue'
import { describeError } from '../../lib/errors'
import { hasShell, openExternal, pickFile, pickSaveFile, revealInFolder } from '../../shell'
import { useDownloadsStore } from '../../stores/downloads'
import { usePlaceStore } from '../../stores/place'
import { useSettingsStore } from '../../stores/settings'
import { useStatusStore } from '../../stores/status'

const PRIVACY_URL = `https://github.com/Adridot/syncbox/blob/v${__APP_VERSION__}/docs/PRIVACY.md`

const { t, te } = useI18n()
const settings = useSettingsStore()
const status = useStatusStore()
const place = usePlaceStore()
const downloads = useDownloadsStore()

const notice = ref<Notice | null>(null)
const busy = ref(false)
/** the file about to replace everything Syncbox knows */
type Inspection = { now: Holdings; then: Holdings; sha256: string }
const replacing = ref<(Inspection & { path: string }) | null>(null)
/** what it replaced: another import brings it back */
const saved = ref('')
const log = ref<{ path?: string; lines: string[] } | null>(null)

/** the first time, macOS asks before a file is opened, sometimes behind the window */
const waiting = ref(false)
async function act(request: () => Promise<string>) {
  busy.value = true
  const timer = setTimeout(() => (waiting.value = true), 1000)
  notice.value = null
  saved.value = ''
  try {
    const text = await request()
    if (text) notice.value = { tone: 'success', text }
  } catch (cause) {
    notice.value = { tone: 'error', text: describeError(cause) }
  }
  clearTimeout(timer)
  busy.value = waiting.value = false
}
/** What was imported holds, even if it cannot be read again right now. */
const reread = () => Promise.all([settings.load(), status.refresh()]).catch(() => {})

// the files are written and read by the engine: the window only names them
async function save(what: 'settings' | 'data', name: string) {
  const path = await pickSaveFile(name)
  // the system dialog has already asked before replacing a file
  if (path)
    await act(async () => {
      await api.post(`/api/${what}/export`, { path, overwrite: true })
      return t('settings.exported', { path })
    })
}
async function importSettings() {
  const path = await pickFile()
  if (!path) return
  await act(async () => {
    const { skipped } = await api.post<{ skipped: Record<string, string> }>(
      '/api/settings/import',
      { path },
    )
    await reread()
    // a folder of the other computer is worth saying; a setting that does not
    // exist any more is not
    const names = Object.keys(skipped)
      .filter((key) => te(`folders.${key}`))
      .map((key) => t(`folders.${key}`))
      .join(', ')
    return names ? t('settings.importedPartly', { names }) : t('settings.imported')
  })
}
/** The file is read in full before the question: a wrong one never gets there. */
async function chooseData() {
  const path = await pickFile()
  if (!path) return
  await act(async () => {
    const found = await api.post<Inspection>('/api/data/inspect', { path })
    replacing.value = { path, ...found }
    return ''
  })
}
async function importData({ path, sha256 }: Inspection & { path: string }) {
  await act(async () => {
    let backup: string | null
    try {
      backup = (await api.post<{ backup: string | null }>('/api/data/import', { path, sha256 })).backup
      place.afterRestore()
      void downloads.afterRestore()
    } catch (cause) {
      if (cause instanceof ApiError && cause.code === 'stale_snapshot') throw new Error(t('plan.stale'))
      // the file is replaced in one go, but nobody said whether it was
      throw cause instanceof NetworkError ? new Error(t('settings.importLost')) : cause
    } finally {
      await reread()
    }
    saved.value = backup ?? ''
    return t(backup ? 'settings.importedSaved' : 'settings.imported')
  })
  replacing.value = null
}
async function readLog(event: Event) {
  if (!(event.target as HTMLDetailsElement).open) return
  log.value = await api.get<{ path?: string; lines: string[] }>('/api/doctor/logs?lines=200').catch(
    (cause) => ({ lines: [describeError(cause)] }),
  )
}
</script>

<template>
  <label class="field">
    <span class="field-label">{{ t('settings.language') }}</span>
    <LanguageSelect />
  </label>

  <NoticeBar :notice="notice" @close="notice = null">
    <button v-if="saved" class="btn-quiet" @click="revealInFolder(saved)">{{ t('settings.showFile') }}</button>
  </NoticeBar>
  <p class="soft" role="status" :class="{ 'sr-only': !waiting }">{{ waiting ? t('settings.waiting') : '' }}</p>
  <template v-if="hasShell()">
    <h2>{{ t('settings.move') }}</h2>
    <p class="soft">{{ t('settings.moveHelp') }}</p>
    <div class="line">
      <span>{{ t('settings.moveData') }}</span>
      <button class="btn-secondary" :disabled="busy" @click="save('data', 'syncbox-data.db')">
        {{ t('settings.export') }}
      </button>
      <button class="btn-secondary" :disabled="busy" @click="chooseData">
        {{ t('settings.import') }}
      </button>
    </div>
    <div class="line">
      <span>{{ t('settings.moveSettings') }}</span>
      <button
        class="btn-secondary"
        :disabled="busy"
        @click="save('settings', 'syncbox-settings.json')"
      >
        {{ t('settings.export') }}
      </button>
      <button class="btn-secondary" :disabled="busy" @click="importSettings">
        {{ t('settings.import') }}
      </button>
    </div>
  </template>

  <h2>{{ t('settings.log') }}</h2>
  <div v-if="status.recovery" class="line">
    <span>{{ t('recovery.title') }}</span>
    <button class="btn-secondary" @click="status.diagnosing = true">{{ t('recovery.open') }}</button>
  </div>
  <details @toggle="readLog">
    <summary>{{ t('settings.logHelp') }}</summary>
    <pre v-if="log" class="path">{{ [...log.lines].reverse().join('\n') }}</pre>
    <button v-if="log?.path && hasShell()" class="btn-secondary" @click="revealInFolder(log.path)">
      {{ t('settings.logFolder') }}
    </button>
  </details>
  <div>
    <button class="link" @click="openExternal(PRIVACY_URL)">{{ t('settings.privacy') }}</button>
  </div>

  <ModalShell
    v-if="replacing"
    :title="t('settings.replaceTitle')"
    :busy="busy"
    @close="replacing = null"
  >
    <p>{{ t('settings.replaceBody') }}</p>
    <BeforeAfter :now="replacing.now" :then="replacing.then" />
    <div class="path">{{ replacing.path }}</div>
    <template #foot>
      <button class="btn-secondary" :disabled="busy" @click="replacing = null">
        {{ t('common.cancel') }}
      </button>
      <button class="btn-danger" :disabled="busy" @click="importData(replacing)">
        {{ t('settings.replaceConfirm') }}
      </button>
    </template>
  </ModalShell>
</template>

<style scoped>
.field {
  align-items: flex-start;
}
.notice {
  margin: 0;
}
.line > span {
  flex: 1;
}
summary {
  color: var(--text-soft);
  cursor: pointer;
}
pre {
  max-height: 320px;
  margin: 10px 0;
  padding: 10px 12px;
  overflow: auto;
  background: var(--bg-side);
  white-space: pre-wrap;
}
</style>

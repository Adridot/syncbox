<script setup lang="ts">
// The two places Syncbox works with. A tick only ever means that the engine
// opened the path, so a stored one is checked again each time this shows.
import { onMounted, reactive } from 'vue'
import { useI18n } from 'vue-i18n'

import { ApiError } from '../api/client'
import { describeError } from '../lib/errors'
import { hasShell, pickDirectory, pickFile } from '../shell'
import { useSettingsStore } from '../stores/settings'
import { useStatusStore } from '../stores/status'

const { t } = useI18n()
const settings = useSettingsStore()
const status = useStatusStore()

const DEFAULT_DATABASE = '~/Library/Pioneer/rekordbox/master.db'
const fields = reactive({
  rekordbox_db_path: { value: '', found: false, error: '', pick: pickFile },
  storage_root: { value: '', found: false, error: '', pick: pickDirectory },
})
type Name = keyof typeof fields

async function save(name: Name) {
  const field = fields[name]
  field.found = false
  field.error = ''
  if (!field.value.trim()) return
  try {
    await settings.update({ [name]: field.value.trim() })
    field.found = true
    if (status.unavailablePaths.includes(name)) void status.refresh()
  } catch (cause) {
    // the engine refuses a place with nothing there: which one, and what to do
    field.error =
      cause instanceof ApiError && cause.status === 400
        ? t(`folders.missing.${name}`)
        : describeError(cause)
  }
}
async function browse(name: Name) {
  const picked = await fields[name].pick()
  if (!picked) return
  fields[name].value = picked
  await save(name)
}

onMounted(async () => {
  if (!settings.loaded) await settings.load().catch(() => {})
  fields.storage_root.value = settings.values?.storage_root ?? ''
  void save('storage_root')
  const database = fields.rekordbox_db_path
  database.value = settings.values?.rekordbox_db_path || DEFAULT_DATABASE
  await save('rekordbox_db_path')
  // first run, and Rekordbox is not at its usual place: let the user say
  if (database.error && !settings.values?.rekordbox_db_path) {
    database.value = ''
    database.error = ''
  }
})
</script>

<template>
  <div v-for="(field, name) in fields" :key="name" class="field">
    <label :for="name">{{ t(`folders.${name}`) }}</label>
    <div class="line">
      <input
        :id="name"
        v-model="field.value"
        :aria-describedby="`${name}-help`"
        :aria-invalid="Boolean(field.error)"
        autocomplete="off"
        :spellcheck="false"
        @change="save(name)"
      />
      <button v-if="hasShell()" class="btn-secondary" @click="browse(name)">
        {{ t('folders.browse') }}
      </button>
    </div>
    <span :id="`${name}-help`" class="field-help" role="status">
      <span v-if="field.error" class="field-error">{{ field.error }}</span>
      <span v-else-if="field.found" class="play">{{ t('folders.found') }}</span>
      {{ t(`folders.${name}_help`) }}
    </span>
  </div>
</template>

<style scoped>
.line {
  display: flex;
  gap: 8px;
}
input {
  flex: 1;
}
</style>

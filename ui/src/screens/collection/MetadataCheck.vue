<script setup lang="ts">
// Titles, artists and remixers written the wrong way. The list is the preview:
// what is ticked is what gets written, to the letter.
import { computed, reactive, ref } from 'vue'
import { useI18n } from 'vue-i18n'

import { api } from '../../api/client'
import type { TitleFix, TitleFixes } from '../../api/types'
import { useCheck } from '../../lib/check'
import { looksSame, trackName } from '../../lib/tracks'
import { useVirtualRows } from '../../lib/virtualRows'
import { useStatusStore } from '../../stores/status'
import CheckFrame from './CheckFrame.vue'

const emit = defineEmits<{ changed: [] }>()
const { t } = useI18n()
const status = useStatusStore()
const check = useCheck<TitleFixes>('/api/smartfixes', () => emit('changed'))

const rows = computed(() => {
  if (!check.data) return null
  const fixed: Record<string, Partial<Record<TitleFix['field'], string>>> = {}
  for (const { content_id, field, after } of check.data.payload)
    (fixed[content_id] ??= {})[field] = after
  return Object.entries(check.data.tracks)
    .map(([id, track]) => ({
      id,
      now: trackName(track),
      after: trackName({ ...track, ...fixed[id] }),
      remixer: fixed[id].remixer,
    }))
    .sort((a, b) => a.now.localeCompare(b.now))
})

/** a track is fixed as a whole, or left as it is */
const left = reactive(new Set<string>())
const kept = computed(() => rows.value?.filter((row) => !left.has(row.id)).length ?? 0)
const toggle = (id: string) => left.delete(id) || left.add(id)
function toggleAll() {
  if (kept.value) rows.value?.forEach((row) => left.add(row.id))
  else left.clear()
}

const fix = () =>
  check.run(async () => {
    const n = kept.value
    await api.post('/api/smartfixes/execute', {
      payload: check.data?.payload.filter((change) => !left.has(change.content_id)),
      fingerprint: check.data?.fingerprint,
    })
    return t('collection.metadata.fixed', n)
  })

const body = ref<HTMLElement | null>(null)
const { rowItems, totalSize, measure, rowStyle } = useVirtualRows(() => rows.value ?? [], body)
</script>

<template>
  <CheckFrame name="metadata" :check="check" :count="rows?.length ?? null">
    <template #actions>
      <button class="btn-play" :disabled="check.busy || status.rbOpen || !kept" @click="fix">
        {{ status.rbOpen ? t('status.closeFirst') : t('collection.metadata.fix', kept) }}
      </button>
    </template>
    <div class="table-body">
      <div class="table-head">
        <input
          type="checkbox"
          :checked="kept > 0"
          :indeterminate="kept > 0 && kept < (rows?.length ?? 0)"
          :aria-label="t('common.selectAll', rows?.length ?? 0)"
          @change="toggleAll"
        />
        <span>{{ t('collection.metadata.now') }}</span>
        <span>{{ t('collection.metadata.after') }}</span>
      </div>
      <div ref="body" class="v-rows" :style="{ height: `${totalSize}px` }">
        <label
          v-for="{ item, row } in rowItems"
          :key="row.id"
          :ref="measure"
          class="row"
          :class="{ dim: left.has(row.id) }"
          :data-index="item.index"
          :style="rowStyle(item)"
        >
          <input type="checkbox" :checked="!left.has(row.id)" @change="toggle(row.id)" />
          <span class="cut soft" :title="row.now">{{ row.now }}</span>
          <span class="cut" :title="row.after">
            {{ row.after === row.now ? '' : row.after }}
            <span v-if="row.after !== row.now && looksSame(row.now, row.after)" class="cue">
              {{ t('collection.metadata.looksSame') }}
            </span>
            {{ row.remixer ? t('collection.metadata.remixer', { name: row.remixer }) : '' }}
          </span>
        </label>
      </div>
    </div>
  </CheckFrame>
</template>

<style scoped>
.table-head,
.row {
  grid-template-columns: 16px minmax(0, 1fr) minmax(0, 1fr);
}
.row {
  cursor: pointer;
}
</style>

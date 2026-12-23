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
import CheckFrame from './CheckFrame.vue'
import ReviewPanel from './ReviewPanel.vue'

const emit = defineEmits<{ changed: [] }>()
const { t } = useI18n()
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
      fixes: fixed[id],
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

const reviewing = ref(false)
const freeze = () => {
  const payload = (check.data?.payload ?? []).filter((change) => !left.has(change.content_id))
  const written = (fixes: object) =>
    Object.entries(fixes).map(([field, name]) => t(`collection.metadata.field.${field}`, { name }))
  return {
    lines: (rows.value ?? [])
      .filter(({ id }) => !left.has(id))
      .map(({ id, now, fixes }) => ({ id, name: now, effect: written(fixes).join(' · ') })),
    review: { payload, fingerprint: check.data?.fingerprint },
  }
}
type Plan = ReturnType<typeof freeze>

const body = ref<HTMLElement | null>(null)
const { rowItems, totalSize, measure, rowStyle } = useVirtualRows(() => rows.value ?? [], body)
</script>

<template>
  <CheckFrame name="metadata" :check="check" :count="rows?.length ?? null">
    <template #actions>
      <button
        :class="reviewing ? 'btn-secondary' : 'btn-primary'"
        :disabled="check.busy || reviewing || !kept"
        @click="reviewing = true"
      >
        {{ t('collection.metadata.review', kept) }}
      </button>
    </template>
    <div class="table-body">
      <div class="table-head">
        <input
          type="checkbox"
          :checked="kept > 0"
          :disabled="check.busy"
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
          <input type="checkbox" :checked="!left.has(row.id)" :disabled="check.busy" @change="toggle(row.id)" />
          <span class="cut soft" :title="row.now">{{ row.now }}</span>
          <span class="cut" :title="row.after">
            {{ row.after === row.now ? '' : row.after }}
            <span v-if="row.after !== row.now && looksSame(row.now, row.after)" class="cue">
              {{ t('collection.metadata.looksSame') }}
            </span>
            {{ row.fixes.remixer ? t('collection.metadata.field.remixer', { name: row.fixes.remixer }) : '' }}
          </span>
        </label>
      </div>
    </div>
    <template v-if="reviewing" #panel>
      <ReviewPanel
        :check="check"
        :title="t('collection.metadata.reviewTitle')"
        :freeze="freeze"
        :send="(review) => api.post('/api/smartfixes/execute', review)"
        :confirm="(plan: Plan) => t('collection.metadata.fix', plan.lines.length)"
        :done="(plan: Plan) => t('collection.metadata.fixed', plan.lines.length)"
        :note="t('collection.metadata.unchanged')"
        @close="reviewing = false"
      />
    </template>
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

<script setup lang="ts">
// Entries without any tag: no playlist built on tags will ever show them. Each
// one gets its own tags, and all of them are written at once.
import { computed, reactive, ref } from 'vue'
import { useI18n } from 'vue-i18n'

import { api } from '../../api/client'
import type { MyTag, UntaggedTrack } from '../../api/types'
import MenuButton from '../../components/MenuButton.vue'
import TagPicker from '../../components/TagPicker.vue'
import { useCheck } from '../../lib/check'
import { trackName } from '../../lib/tracks'
import { useVirtualRows } from '../../lib/virtualRows'
import { useStatusStore } from '../../stores/status'
import CheckFrame from './CheckFrame.vue'
import RemoveModal from './RemoveModal.vue'

const emit = defineEmits<{ changed: [] }>()
const { t } = useI18n()
const status = useStatusStore()
const check = useCheck<{ tracks: UntaggedTrack[] }>('/api/untagged', () => emit('changed'))
const tracks = computed(() => check.data?.tracks.map((track) => ({ ...track, id: track.content_id })))
const removing = ref<UntaggedTrack | null>(null)

const catalog = ref<MyTag[]>([])
void api
  .get<{ tags: MyTag[] }>('/api/mytags')
  .then(({ tags }) => (catalog.value = tags))
  .catch(() => {}) // the list below says what is wrong

const picked = reactive<Record<string, string[]>>({})
const toWrite = computed(() =>
  (tracks.value ?? []).filter((track) => picked[track.id]?.length).map((track) => track.id),
)
const apply = () =>
  check.run(async () => {
    const ids = toWrite.value
    await api.post('/api/untagged/tag', {
      tags: Object.fromEntries(ids.map((id) => [id, picked[id]])),
    })
    return t('library.applied', ids.length)
  })
const remove = (track: UntaggedTrack) =>
  check.run(async () => {
    await api.post('/api/untagged/delete', { content_ids: [track.content_id] })
    return t('collection.removed', { track: trackName(track) })
  })

const body = ref<HTMLElement | null>(null)
const { rowItems, totalSize, measure, rowStyle } = useVirtualRows(() => tracks.value ?? [], body)
</script>

<template>
  <CheckFrame name="untagged" :check="check" :count="tracks?.length ?? null">
    <template #actions>
      <button
        v-if="toWrite.length"
        class="btn-play"
        :disabled="check.busy || status.rbOpen"
        @click="apply"
      >
        {{ status.rbOpen ? t('status.closeToApply') : t('events.apply', toWrite.length) }}
      </button>
    </template>
    <div class="table-body">
      <div ref="body" class="v-rows" :style="{ height: `${totalSize}px` }">
        <div
          v-for="{ item, row } in rowItems"
          :key="row.id"
          :ref="measure"
          class="row"
          :data-index="item.index"
          :style="rowStyle(item)"
        >
          <span class="cut" :title="row.title ?? ''">{{ row.title || t('track.untitled') }}</span>
          <span class="cut soft" :title="row.artist ?? ''">{{ row.artist }}</span>
          <TagPicker
            :model-value="picked[row.id] ?? []"
            :catalog="catalog"
            :label="t('tags.add')"
            @update:model-value="picked[row.id] = $event"
          />
          <span class="row-actions">
            <MenuButton :label="t('common.more')">
              <button class="danger" role="menuitem" @click="removing = row">
                {{ t('collection.remove') }}
              </button>
            </MenuButton>
          </span>
          <span v-if="row.category !== 'review'" class="row-note">
            {{ t(`collection.untagged.category.${row.category}`) }}
          </span>
        </div>
      </div>
    </div>
    <RemoveModal
      v-if="removing"
      :track="removing"
      :body="t('collection.untagged.removeBody')"
      @close="removing = null"
      @confirm="remove"
    />
  </CheckFrame>
</template>

<style scoped>
.row {
  grid-template-columns: minmax(0, 4fr) minmax(0, 2fr) minmax(0, 5fr) 28px;
}
.tags {
  padding: 3px 0;
}
</style>

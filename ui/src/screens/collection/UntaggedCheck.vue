<script setup lang="ts">
// Entries without any tag: no playlist built on tags will ever show them. Each
// one gets its own tags, and all of them are read again, then written at once.
import { computed, reactive, ref } from 'vue'
import { useI18n } from 'vue-i18n'

import { ApiError, api } from '../../api/client'
import type { MyTag, UntaggedList, UntaggedTrack } from '../../api/types'
import MenuButton from '../../components/MenuButton.vue'
import TagPicker from '../../components/TagPicker.vue'
import TrackTitle from '../../components/TrackTitle.vue'
import { useCheck, whereIs } from '../../lib/check'
import { useRefreshOnReturn } from '../../lib/refresh'
import { trackName } from '../../lib/tracks'
import { useVirtualRows } from '../../lib/virtualRows'
import CheckFrame from './CheckFrame.vue'
import RemoveModal from './RemoveModal.vue'
import ReviewPanel from './ReviewPanel.vue'

const emit = defineEmits<{ changed: [] }>()
const { t } = useI18n()
const check = useCheck<UntaggedList>('/api/untagged', () => emit('changed'))
const tracks = computed(() => check.data?.tracks.map((track) => ({ ...track, id: track.content_id })))
const removing = ref<UntaggedTrack | null>(null)

const catalog = ref<MyTag[]>([])
useRefreshOnReturn(() =>
  api
    .get<{ tags: MyTag[] }>('/api/mytags')
    .then(({ tags }) => void (catalog.value = tags))
    .catch(() => {}), // the list below says what is wrong
)

const picked = reactive<Record<string, string[]>>({})
const reviewing = ref(false)
const freeze = () => {
  const chosen = (tracks.value ?? []).filter((track) => picked[track.id]?.length)
  return {
    lines: chosen.map((track) => ({
      id: track.id, name: trackName(track), effect: `+ ${picked[track.id].join(', ')}`,
    })),
    review: {
      tags: Object.fromEntries(chosen.map(({ id }) => [id, [...picked[id]]])),
      fingerprint: check.data?.fingerprint,
    },
  }
}
type Plan = ReturnType<typeof freeze>
const toWrite = computed(() => freeze().lines.length)
const remove = (track: UntaggedTrack) =>
  check.run(async () => {
    const { skipped } = await api.post<{ skipped: unknown[] }>('/api/untagged/delete', {
      content_ids: [track.content_id],
    })
    // it was tagged or removed in Rekordbox since: it is not gone thanks to us
    if (skipped.length) throw new ApiError(409, { error: 'stale_snapshot', message: '' })
    return t('collection.removed', { track: trackName(track) })
  })

const body = ref<HTMLElement | null>(null)
const { rowItems, totalSize, measure, rowStyle } = useVirtualRows(() => tracks.value ?? [], body)
</script>

<template>
  <CheckFrame name="untagged" :check="check" :count="tracks?.length ?? null">
    <template #actions>
      <button
        v-if="toWrite"
        :class="reviewing ? 'btn-secondary' : 'btn-primary'"
        :disabled="check.busy || reviewing"
        @click="reviewing = true"
      >
        {{ t('collection.untagged.review', toWrite) }}
      </button>
    </template>
    <div class="table-body">
      <div class="table-head">
        <span class="title-heading">{{ t('events.column.title') }}</span>
        <span class="artist">{{ t('events.column.artist') }}</span>
        <span>{{ t('library.tag') }}</span>
      </div>
      <div ref="body" class="v-rows" :style="{ height: `${totalSize}px` }">
        <div
          v-for="{ item, row } in rowItems"
          :key="row.id"
          :ref="measure"
          class="row"
          :data-index="item.index"
          :style="rowStyle(item)"
        >
          <TrackTitle :track="row" :unnamed="t('track.untitled')" />
          <span class="artist cut dim" :title="row.artist ?? ''">{{ row.artist }}</span>
          <TagPicker
            :model-value="picked[row.id] ?? []"
            :catalog="catalog"
            :label="t('tags.add')"
            :disabled="check.busy"
            @update:model-value="picked[row.id] = $event"
          />
          <span class="row-actions">
            <!-- out of reach is not lost: the engine refuses to remove it -->
            <MenuButton v-if="!row.unreachable" :label="t('common.more')">
              <button class="danger" role="menuitem" @click="removing = row">
                {{ t('collection.remove') }}
              </button>
            </MenuButton>
          </span>
          <span v-if="row.unreachable" class="row-note">{{ whereIs(row) }}</span>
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
    <template v-if="reviewing" #panel>
      <ReviewPanel
        :check="check"
        :title="t('collection.untagged.reviewTitle')"
        :freeze="freeze"
        :send="(review) => api.post('/api/untagged/tag', review)"
        :confirm="(plan: Plan) => t('library.confirm', plan.lines.length)"
        :done="(plan: Plan) => t('library.applied', plan.lines.length)"
        :note="t('collection.untagged.unchanged')"
        @close="reviewing = false"
      />
    </template>
  </CheckFrame>
</template>

<style scoped>
.table-head,
.row {
  grid-template-columns: minmax(0, 4fr) minmax(0, 2fr) minmax(190px, 5fr) 28px;
}
.row-note {
  padding-left: var(--track-indent);
  margin-top: 0;
}
@container (max-width: 670px) {
  .table-head,
  .row {
    grid-template-columns: minmax(0, 1fr) minmax(160px, 0.9fr) 28px;
  }
}
.tags {
  padding: 3px 0;
}
</style>

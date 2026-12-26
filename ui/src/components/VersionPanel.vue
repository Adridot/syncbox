<script setup lang="ts">
import { computed, watch } from 'vue'
import { useI18n } from 'vue-i18n'

import type { EventSummary, MatchCandidate } from '../api/types'
import type { EventRow } from '../lib/eventWork'
import { formatDuration, trackName } from '../lib/tracks'
import { useVersionChoice } from '../lib/useVersionChoice'
import { openExternal } from '../shell'
import { useStatusStore } from '../stores/status'
import MenuButton from './MenuButton.vue'
import SidePanel from './SidePanel.vue'
import PreviewSleeve from './PreviewSleeve.vue'
import VersionChoice from './VersionChoice.vue'

const props = defineProps<{
  event: EventSummary
  row: EventRow
  /** ticked earlier, before the panel was left */
  ticked?: string
  onLinked: (id: number) => void
}>()
const emit = defineEmits<{ close: []; remove: []; tick: [contentId: string | null] }>()
const { t } = useI18n()
const status = useStatusStore()

const track = props.row.track
// An ambiguous match can carry the engine's best guess. It is not a decision.
const current = track.status === 'matched' ? track.content_id : null
const { candidates, otherRequests, selected, busy, error, choose, load } = useVersionChoice(
  `/api/events/${props.event.id}/tracks/${track.id}`,
  (found) => found.find((one) => one.content_id === props.ticked)?.content_id ?? current,
  // The user may already be inspecting another track when the write finishes.
  () => props.onLinked(track.id),
)
watch(selected, (contentId) => emit('tick', contentId))
/** the one to find again on return: its group must not come back folded */
const kept = props.ticked
const locked = computed(() => busy.value || status.recoveryPending)
// Always show the namesakes and the linked file. A low, nonzero score alone
// used to expand a full page of unrelated tracks on large collections.
const alike = (one: MatchCandidate, index: number) =>
  one.same_title_artist || one.content_id === current || one.confidence === 100 ||
  (index < 2 && one.confidence > 0)
const near = computed(() => candidates.value?.filter(alike) ?? [])
const far = computed(() => candidates.value?.filter((one, index) => !alike(one, index)) ?? [])
const picked = computed(() => candidates.value?.find((one) => one.content_id === selected.value))
</script>

<template>
  <SidePanel :title="t('version.panel')" @close="emit('close')">
    <template #context>
      <div class="request identity">
        <PreviewSleeve :track="track" />
        <div>
          <h2>{{ track.title || t('track.untitled') }}</h2>
          <p class="dim">{{ track.artist }}</p>
          <p v-if="track.duration_ms" class="soft">
            {{ t('version.wanted', { duration: formatDuration(track.duration_ms) }) }}
          </p>
        </div>
        <MenuButton :label="t('common.more')">
          <button v-if="track.source_url" role="menuitem" @click="openExternal(track.source_url)">
            {{ t('events.openSource') }}
          </button>
          <button class="danger" role="menuitem" :disabled="locked" @click="emit('remove')">
            {{ t('events.remove') }}
          </button>
        </MenuButton>
      </div>
    </template>

    <p v-if="!candidates && !error" role="status">{{ t('common.loading') }}</p>
    <p v-else-if="candidates && !candidates.length">{{ t('version.none') }}</p>
    <div v-else-if="candidates" class="choices" role="radiogroup" :aria-label="t('version.panel')">
      <template v-for="(list, index) in [near, far]" :key="index">
        <component
          :is="index && near.length ? 'details' : 'div'"
          v-if="list.length"
          :open="list.some((one) => one.content_id === kept) || undefined"
        >
          <summary v-if="index && near.length">{{ t('version.others', list.length) }}</summary>
          <VersionChoice
            v-for="one in list"
            :key="one.content_id"
            v-model="selected"
            :candidate="one"
            :candidates="candidates"
            :busy="busy"
          />
        </component>
      </template>
    </div>
    <div class="scope">
      <div>
        <strong>{{ event.name }} #{{ row.n }}</strong>
        <span :class="picked ? 'play' : 'cue'">{{ picked ? formatDuration(picked.duration_ms) : t('version.pending') }}</span>
      </div>
      <div v-for="other in otherRequests" :key="`${other.name}-${other.position}`" class="dim">
        <span>{{ other.name }} #{{ other.position }}</span>
        <span>{{ t('version.unchanged') }}</span>
      </div>
      <p class="dim">{{ t('version.untouched') }}</p>
    </div>
    <p v-if="error" class="field-error" role="alert">{{ error }}</p>
    <button v-if="error && !candidates" class="btn-secondary" @click="load">{{ t('common.retry') }}</button>
    <template v-if="candidates" #foot>
      <button
        v-if="picked && selected !== current"
        class="btn-primary"
        :disabled="locked"
        :title="trackName(picked)"
        @click="choose(selected)"
      >
        <span class="cut">{{ t('version.link', { name: event.name }) }}</span>
      </button>
      <p v-else-if="candidates.length" class="dim">
        {{ t(current ? 'version.current' : 'version.pick') }}
      </p>
      <button class="btn-quiet" :disabled="locked" @click="choose(null)">
        {{ t('version.reject') }}
      </button>
    </template>
  </SidePanel>
</template>

<style scoped>
.scope > div {
  display: flex;
  align-items: center;
  gap: 10px;
  justify-content: space-between;
  margin-bottom: 5px;
}
.request > div, .scope strong {
  flex: 1;
  min-width: 0;
}
summary {
  padding: 8px 0;
  color: var(--text-soft);
  cursor: pointer;
}
.scope > div > :last-child {
  flex: none;
}
.scope p {
  margin-top: 10px;
}
</style>

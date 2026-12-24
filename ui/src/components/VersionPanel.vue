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
import TrackSleeve from './TrackSleeve.vue'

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
    <div class="request">
      <TrackSleeve :title="track.title" :artist="track.artist" :cover="track.cover_url" />
      <div>
        <h2>{{ track.title || t('track.untitled') }}</h2>
        <p class="dim">
          {{ track.artist }}
          <template v-if="track.duration_ms">
            · {{ t('version.wanted', { duration: formatDuration(track.duration_ms) }) }}
          </template>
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

    <p v-if="!candidates && !error" role="status">{{ t('common.loading') }}</p>
    <p v-else-if="candidates && !candidates.length">{{ t('version.none') }}</p>
    <div v-else-if="candidates" class="choices" role="radiogroup" :aria-label="t('version.panel')">
      <template v-for="(list, index) in [near, far]" :key="index">
        <component
          :is="index && near.length ? 'details' : 'div'"
          v-if="list.length"
          class="choices"
          :open="list.some((one) => one.content_id === kept) || undefined"
        >
          <summary v-if="index && near.length">{{ t('version.others', list.length) }}</summary>
          <label v-for="one in list" :key="one.content_id" class="choice">
            <input v-model="selected" type="radio" name="version" :value="one.content_id" :disabled="busy" />
            <span>
              <b>{{ one.title || t('track.untitled') }}</b>
              <span class="dim">
                {{ [one.artist, one.format, one.bit_rate && `${one.bit_rate} kbps`].filter(Boolean).join(' · ') }}
              </span>
              <span class="dim">{{ t(`analysis.${one.analysed ?? 'unknown'}`) }}</span>
            </span>
            <span class="duration">{{ formatDuration(one.duration_ms) }}</span>
          </label>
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
.request, .scope > div {
  display: flex;
  align-items: center;
  gap: 10px;
}
.request > div, .scope strong {
  flex: 1;
  min-width: 0;
}
.request .sleeve {
  width: 40px;
  height: 40px;
}
.request h2 {
  font-size: 18px;
  line-height: 1.3;
}
.choices {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
summary {
  color: var(--text-soft);
  cursor: pointer;
}
details > .choice {
  margin-top: 8px;
}
.choice {
  align-items: center;
  padding: 9px 10px;
  border-color: var(--line-strong);
}
.choice:hover {
  background: var(--bg-high);
}
.choice:has(input:checked) {
  border-color: var(--play);
  background: var(--bg-active);
}
.choice > span:nth-child(2) > * {
  display: block;
}
.duration {
  flex: none;
}
.scope {
  border-top: 1px solid var(--line);
  padding-top: 12px;
}
.scope > div {
  justify-content: space-between;
  margin-bottom: 5px;
}
.scope > div > :last-child {
  flex: none;
}
.scope p {
  margin-top: 10px;
}
</style>

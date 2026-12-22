<script setup lang="ts">
// Which file of the collection plays at this place of this event. Nothing is
// ticked in advance as long as nobody chose, and nothing is written yet.
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

import type { EventSummary, MatchCandidate } from '../api/types'
import type { EventRow } from '../lib/eventWork'
import { formatDuration, trackName } from '../lib/tracks'
import { useVersionChoice } from '../lib/useVersionChoice'
import SidePanel from './SidePanel.vue'

const props = defineProps<{ event: EventSummary; row: EventRow }>()
const emit = defineEmits<{ close: []; chosen: [] }>()
const { t } = useI18n()

const track = props.row.track
// for a track to choose, the engine's best guess is only a guess
const current = track.status === 'matched' ? track.content_id : null
const { candidates, selected, busy, error, choose } = useVersionChoice(
  `/api/events/${props.event.id}/tracks/${track.id}`,
  () => current,
  () => emit('chosen'),
)
const alike = (one: MatchCandidate) => one.confidence > 0 || one.content_id === current
const near = computed(() => candidates.value?.filter(alike) ?? [])
const far = computed(() => candidates.value?.filter((one) => !alike(one)) ?? [])
const picked = computed(() => candidates.value?.find((one) => one.content_id === selected.value))
</script>

<template>
  <SidePanel :title="t('version.panel')" @close="emit('close')">
    <div>
      <h2>{{ track.title || t('track.untitled') }}</h2>
      <p class="dim">
        {{ track.artist }}
        <template v-if="track.duration_ms">
          · {{ t('version.wanted', { duration: formatDuration(track.duration_ms) }) }}
        </template>
      </p>
    </div>
    <p v-if="!candidates && !error" role="status">{{ t('common.loading') }}</p>
    <p v-else-if="candidates && !candidates.length">{{ t('version.none') }}</p>
    <template v-for="(list, index) in [near, far]" :key="index">
      <component :is="index ? 'details' : 'div'" v-if="list.length" class="choices">
        <summary v-if="index">{{ t('version.others', list.length) }}</summary>
        <label v-for="one in list" :key="one.content_id" class="choice">
          <input v-model="selected" type="radio" name="version" :value="one.content_id" />
          <span>
            <b>{{ one.title || t('track.untitled') }}</b>
            <span class="dim">
              {{ one.artist }}
              <template v-if="one.bit_rate">· {{ one.bit_rate }} kbps</template>
            </span>
          </span>
          <span>{{ formatDuration(one.duration_ms) }}</span>
        </label>
      </component>
    </template>
    <p v-if="candidates?.length" class="dim">{{ t('version.untouched') }}</p>
    <p v-if="error" class="field-error" role="alert">{{ error }}</p>
    <template v-if="candidates?.length" #foot>
      <button
        v-if="picked && selected !== current"
        class="btn-primary"
        :disabled="busy"
        :title="trackName(picked)"
        @click="choose(selected)"
      >
        {{ t('version.link', { name: event.name }) }}
      </button>
      <p v-else class="dim">{{ t('version.pick') }}</p>
      <button class="btn-quiet" :disabled="busy" @click="choose(null)">
        {{ t('version.noneFits') }}
      </button>
    </template>
  </SidePanel>
</template>

<style scoped>
.choices {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
details > .choice {
  margin-top: 8px;
}
.choice > span:nth-child(2) > * {
  display: block;
}
</style>

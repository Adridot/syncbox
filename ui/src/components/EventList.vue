<script setup lang="ts">
// The events, each with its day and how much it still waits for. The same list
// in the left column and, when a small window hides it, in the side panel.
import { useI18n } from 'vue-i18n'

import type { EventSummary } from '../api/types'
import { vArrowKeys } from '../lib/arrowKeys'
import { fromDay, formatDate, formatMonth } from '../lib/dates'
import { countGroups, sizeOf } from '../lib/groups'
import Icon from './Icon.vue'

defineProps<{ events: EventSummary[]; selectedId: number | null }>()
const emit = defineEmits<{ select: [id: number] }>()
/** events ticked for deletion; null = not choosing */
const picked = defineModel<number[] | null>('picked', { default: null })
const { t } = useI18n()

function state(event: EventSummary): string {
  if (event.delete_phase) return t('events.unfinished')
  const counts = countGroups(event.counts)
  const waiting = counts.find + counts.choose + counts.unchecked + counts.ready
  if (waiting) return t('events.pending', waiting)
  if (counts.left) return t('events.leftPlaylist', counts.left)
  if (!sizeOf(counts) && counts.ignored) return t('work.count.ignored', counts.ignored)
  return t(sizeOf(counts) ? 'events.allApplied' : 'events.noTracks')
}
</script>

<template>
  <ul v-arrow-keys>
    <li v-for="event in events" :key="event.id">
      <component
        :is="picked ? 'label' : 'button'"
        class="split-item item"
        :aria-current="!picked && event.id === selectedId ? 'true' : undefined"
        :title="event.name"
        @click="picked || emit('select', event.id)"
      >
        <input v-if="picked" v-model="picked" type="checkbox" :value="event.id" />
        <time v-if="event.held_on" class="day" :datetime="event.held_on">
          <span class="sr-only">{{ formatDate(fromDay(event.held_on)) }}</span>
          <span aria-hidden="true">{{ fromDay(event.held_on).getDate() }}</span>
          <small aria-hidden="true">{{ formatMonth(fromDay(event.held_on)) }}</small>
        </time>
        <span v-else class="day">
          <Icon name="events" /><span class="sr-only">{{ t('events.noDate') }}</span>
        </span>
        <span class="text">
          <span class="name">
            <span class="cut">{{ event.name }}</span>
            <template v-if="event.pinned">
              <Icon name="pin" /><span class="sr-only">{{ t('events.pinned') }}</span>
            </template>
          </span>
          <span class="state">{{ state(event) }}</span>
        </span>
      </component>
    </li>
  </ul>
</template>

<style scoped>
ul {
  margin: 0;
  padding: 0;
  list-style: none;
}
.item {
  display: flex;
  align-items: center;
  gap: 10px;
  min-height: 56px;
  margin-bottom: 2px;
  padding: 7px 8px;
}
.item[aria-current='true'] {
  background: #293e39;
}
.day {
  display: flex;
  flex: none;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  width: 34px;
  height: 36px;
  border-radius: 5px;
  background: var(--bg-high);
  color: var(--text-soft);
  font-size: 15px;
  font-weight: 600;
  line-height: 1;
}
.day small {
  margin-top: 2px;
  font-size: 10px;
  font-weight: 500;
}
.item[aria-current='true'] .day {
  background: var(--play);
  color: var(--play-ink);
}
.text {
  flex: 1;
  min-width: 0;
}
.item .name {
  display: flex;
  align-items: center;
  gap: 5px;
  font-weight: 600;
}
.item .state {
  margin-top: 2px;
}
.name .icon {
  flex: none;
  width: 12px;
  color: var(--text-dim);
}
</style>

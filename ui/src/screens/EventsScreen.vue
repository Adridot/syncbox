<script setup lang="ts">
// The home screen: every event with what is left to do in it, newest first,
// and the open one beside it.
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'

import { api } from '../api/client'
import type { EventSummary } from '../api/types'
import DeleteEventsModal from '../components/DeleteEventsModal.vue'
import EventDetail from '../components/EventDetail.vue'
import Icon from '../components/Icon.vue'
import NewEventModal from '../components/NewEventModal.vue'
import NoticeBar, { type Notice } from '../components/NoticeBar.vue'
import { describeError } from '../lib/errors'
import { countGroups, sizeOf } from '../lib/groups'
import { useRefreshOnReturn } from '../lib/refresh'

const { t } = useI18n()

const events = ref<EventSummary[] | null>(null)
const selectedId = ref<number | null>(null)
const loadError = ref('')
const notice = ref<Notice | null>(null)
const creating = ref(false)
/** events ticked for deletion; null = not choosing */
const picked = ref<number[] | null>(null)
const deleting = ref<EventSummary[] | null>(null)

async function load() {
  try {
    const list = (await api.get<{ events: EventSummary[] }>('/api/events')).events
    events.value = list.sort((a, b) => b.id - a.id)
    if (!list.some((event) => event.id === selectedId.value)) selectedId.value = list[0]?.id ?? null
    loadError.value = ''
  } catch (cause) {
    loadError.value = describeError(cause)
  }
}
useRefreshOnReturn(load)

const selected = computed(() => events.value?.find((event) => event.id === selectedId.value))

/** One line per event: what is left to do, or that nothing is. */
function state(event: EventSummary): { text: string; todo: boolean } {
  const counts = countGroups(event.counts)
  const todo = [
    counts.find && t('events.toFind', counts.find),
    counts.choose && t('events.toChoose', counts.choose),
    counts.ready && t('events.toApply', counts.ready),
    counts.left && t('events.leftPlaylist', counts.left),
  ].filter(Boolean)
  if (todo.length) return { text: todo.join(', '), todo: true }
  const size = sizeOf(counts)
  return { text: size ? t('events.allInRekordbox', size) : t('events.noTracks'), todo: false }
}

function onCreated(event: EventSummary) {
  creating.value = false
  selectedId.value = event.id
  void load()
}
function onDeleted(n: number) {
  deleting.value = null
  picked.value = null
  notice.value = { tone: 'success', text: t('deleteEvents.done', n) }
  void load()
}
const pickedEvents = computed(
  () => events.value?.filter((event) => picked.value?.includes(event.id)) ?? [],
)
</script>

<template>
  <div class="split">
    <aside class="split-list">
      <div class="split-head">
        <button class="btn-secondary" @click="creating = true">
          <Icon name="plus" />{{ t('events.new') }}
        </button>
        <span class="spacer" />
        <button
          v-if="events && events.length > 1"
          class="btn-quiet"
          :aria-pressed="picked !== null"
          @click="picked = picked ? null : []"
        >
          {{ t(picked ? 'common.done' : 'common.select') }}
        </button>
      </div>
      <ul class="split-items">
        <li v-for="event in events ?? []" :key="event.id">
          <label v-if="picked" class="split-item pick">
            <input v-model="picked" type="checkbox" :value="event.id" />
            <span class="cut">
              <span class="name cut">{{ event.name }}</span>
              <span class="state cut">{{ state(event).text }}</span>
            </span>
          </label>
          <button
            v-else
            class="split-item"
            :aria-current="event.id === selectedId"
            @click="selectedId = event.id"
          >
            <span class="name cut">{{ event.name }}</span>
            <span class="state cut" :class="{ cue: state(event).todo }">{{ state(event).text }}</span>
          </button>
        </li>
      </ul>
      <div v-if="picked" class="split-foot">
        <button
          class="btn-danger"
          :disabled="!pickedEvents.length"
          @click="deleting = pickedEvents"
        >
          {{ t('events.deletePicked', pickedEvents.length) }}
        </button>
      </div>
    </aside>

    <div class="split-detail">
      <NoticeBar class="top" :notice="notice" @close="notice = null" />
      <div v-if="loadError" class="empty">
        <p role="alert">{{ loadError }}</p>
        <button class="btn-secondary" @click="load">{{ t('common.retry') }}</button>
      </div>
      <EventDetail
        v-else-if="selected"
        :key="selected.id"
        :event="selected"
        @changed="load"
        @delete="deleting = [selected]"
      />
      <div v-else-if="events" class="empty">
        <h2>{{ t('events.noneTitle') }}</h2>
        <p>{{ t('events.noneBody') }}</p>
        <button class="btn-primary" @click="creating = true">{{ t('newEvent.title') }}</button>
      </div>
    </div>

    <NewEventModal v-if="creating" @close="creating = false" @created="onCreated" />
    <DeleteEventsModal
      v-if="deleting"
      :events="deleting"
      @close="deleting = null"
      @deleted="onDeleted"
    />
  </div>
</template>

<style scoped>
.pick {
  display: flex;
  align-items: center;
  gap: 10px;
}
.top {
  margin-top: 10px;
}
.split-detail > :deep(.split-detail) {
  flex: 1;
}
</style>

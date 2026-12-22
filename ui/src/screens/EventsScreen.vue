<script setup lang="ts">
// The home screen: every event, the pinned and the nearest first, and beside
// them the one the user was working on.
import { computed, nextTick, ref } from 'vue'
import { useI18n } from 'vue-i18n'

import { api } from '../api/client'
import type { EventSummary } from '../api/types'
import DeleteEventsModal from '../components/DeleteEventsModal.vue'
import EventDetail from '../components/EventDetail.vue'
import EventList from '../components/EventList.vue'
import Icon from '../components/Icon.vue'
import MenuButton from '../components/MenuButton.vue'
import NewEventModal from '../components/NewEventModal.vue'
import NoticeBar, { type Notice } from '../components/NoticeBar.vue'
import { describeError } from '../lib/errors'
import { orderEvents } from '../lib/eventList'
import { useRefreshOnReturn } from '../lib/refresh'
import { useDownloadsStore } from '../stores/downloads'
import { usePlaceStore } from '../stores/place'
import { useStatusStore } from '../stores/status'

const { t } = useI18n()
const place = usePlaceStore()
const status = useStatusStore()
const downloads = useDownloadsStore()

const events = ref<EventSummary[] | null>(null)
const selectedId = ref<number | null>(null)
const loadError = ref('')
const notice = ref<Notice | null>(null)
/** the event whose name and day are edited; 'new' = one to create */
const editing = ref<EventSummary | 'new' | null>(null)
/** events ticked for deletion; null = not choosing */
const picked = ref<number[] | null>(null)
const deleting = ref<EventSummary[] | null>(null)

let latest = 0
async function load() {
  const request = ++latest
  try {
    const list = orderEvents((await api.get<{ events: EventSummary[] }>('/api/events')).events)
    if (request !== latest) return
    // A restore can reuse a numeric ID. Never retarget an open panel or
    // retain a tick for a different event.
    const sameEvent = (old: EventSummary) =>
      list.some((event) => event.id === old.id && event.created_at === old.created_at)
    if (picked.value) picked.value = pickedEvents.value.filter(sameEvent).map((event) => event.id)
    if (!selected.value || !sameEvent(selected.value)) {
      const { id, gone } = place.reopen(list)
      if (gone) notice.value = { tone: 'info', text: t('events.gone', { name: gone }) }
      // told once; the choice is the user's from here
      if (gone && place.last !== null) place.forget(place.last)
      selectedId.value = events.value || gone ? null : id
    }
    events.value = list
    if (selected.value) place.visit(selected.value, list)
    loadError.value = ''
  } catch (cause) {
    if (request === latest) loadError.value = describeError(cause)
  }
}
useRefreshOnReturn(load)

const selected = computed(() => events.value?.find((event) => event.id === selectedId.value))
function select(id: number) {
  selectedId.value = id
  notice.value = null
  if (selected.value) place.visit(selected.value, events.value ?? [])
}
const column = ref<HTMLElement | null>(null)
/** From the panel, that closes with it: the keyboard goes on in the column. */
async function selectFromPanel(id: number) {
  select(id)
  await nextTick()
  column.value?.querySelector<HTMLElement>('[aria-current="true"]')?.focus()
}

async function onSaved(event: EventSummary) {
  const created = editing.value === 'new'
  editing.value = null
  await load()
  if (created) select(event.id)
}
function onDeleted(n: number) {
  for (const { id } of deleting.value ?? []) place.forget(id)
  deleting.value = null
  picked.value = null
  void downloads.resume() // theirs went with them
  notice.value = { tone: 'success', text: t('deleteEvents.done', n) }
  void load()
}
const pickedEvents = computed(
  () => events.value?.filter((event) => picked.value?.includes(event.id)) ?? [],
)
</script>

<template>
  <div class="split">
    <aside ref="column" class="split-list" :aria-label="t('events.mine')">
      <div class="split-head">
        <h2 class="dim">{{ t('events.mine') }}</h2>
        <span class="spacer" />
        <button v-if="picked" class="btn-quiet" @click="picked = null">
          {{ t('common.done') }}
        </button>
        <template v-else-if="!status.recoveryPending">
          <MenuButton v-if="events && events.length > 1" :label="t('common.more')">
            <button role="menuitem" @click="picked = []">{{ t('events.pickToDelete') }}</button>
          </MenuButton>
          <button
            class="btn-icon"
            :aria-label="t('newEvent.title')"
            :title="t('newEvent.title')"
            @click="editing = 'new'"
          >
            <Icon name="plus" />
          </button>
        </template>
      </div>
      <EventList
        v-model:picked="picked"
        class="split-items"
        :events="events ?? []"
        :selected-id="selectedId"
        @select="select"
      />
      <div v-if="picked" class="split-foot">
        <button
          class="btn-danger"
          :disabled="!pickedEvents.length || status.recoveryPending"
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
      <p v-else-if="!events" class="empty" role="status">{{ t('common.loading') }}</p>
      <EventDetail
        v-else-if="selected"
        :key="selected.id"
        class="detail"
        :event="selected"
        :events="events"
        @changed="load"
        @edit="editing = selected"
        @delete="deleting = [selected]"
        @select="selectFromPanel"
      />
      <p v-else-if="events.length" class="empty">{{ t('events.pickOne') }}</p>
      <div v-else class="empty">
        <h2>{{ t('events.noneTitle') }}</h2>
        <p>{{ t('events.noneBody') }}</p>
        <button class="btn-primary" :disabled="status.recoveryPending" @click="editing = 'new'">
          {{ t('newEvent.title') }}
        </button>
      </div>
    </div>

    <NewEventModal
      v-if="editing"
      :event="editing === 'new' ? undefined : editing"
      @close="editing = null"
      @saved="onSaved"
    />
    <DeleteEventsModal
      v-if="deleting"
      :events="deleting"
      @close="deleting = null"
      @deleted="onDeleted"
    />
  </div>
</template>

<style scoped>
.split:not(:has(.side-panel)) {
  grid-template-columns: 190px minmax(0, 1fr);
}
@media (min-width: 1101px) {
  .split {
    grid-template-columns: 190px minmax(0, 1fr);
  }
}
.split-head {
  gap: 0;
  padding: 10px 6px 6px 14px;
}
.split-head h2 {
  font-size: var(--size-body);
  font-weight: 500;
}
.split-items {
  padding: 0 6px 12px;
}
.top {
  margin-top: 10px;
}
.detail {
  flex: 1;
}
</style>

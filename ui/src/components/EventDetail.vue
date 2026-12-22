<script setup lang="ts">
// One event: what it holds, what is left to do, and the button that does it.
import { computed, onActivated, onBeforeUnmount, onDeactivated, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'

import { api } from '../api/client'
import type { EventSummary, EventTrack } from '../api/types'
import { acquisitionDetails, acquisitionError } from '../lib/acquisition'
import { describeError } from '../lib/errors'
import {
  type GroupFilter,
  countStatuses,
  eventTracks,
  followsPlaylist,
  groupOf,
  sizeOf,
} from '../lib/groups'
import { useLeads } from '../lib/leads'
import { useRefreshOnReturn } from '../lib/refresh'
import { formatDuration, isDownloading, stateLabel, toneOf, trackName } from '../lib/tracks'
import { useVirtualRows } from '../lib/virtualRows'
import { openExternal, revealInFolder } from '../shell'
import { downloadKey, useDownloadsStore } from '../stores/downloads'
import { useStatusStore } from '../stores/status'
import AddTracks from './AddTracks.vue'
import ApplyEventModal from './ApplyEventModal.vue'
import ChooseVersionModal from './ChooseVersionModal.vue'
import DownloadAll from './DownloadAll.vue'
import EditableTitle from './EditableTitle.vue'
import FindActions from './FindActions.vue'
import GroupFilters from './GroupFilters.vue'
import MenuButton from './MenuButton.vue'
import NoticeBar, { type Notice } from './NoticeBar.vue'
import RemoveTracksModal from './RemoveTracksModal.vue'
import SpotifyAttributionLink from './SpotifyAttributionLink.vue'
import TrackLight from './TrackLight.vue'
import TrackStrip from './TrackStrip.vue'

const props = defineProps<{ event: EventSummary }>()
const emit = defineEmits<{ changed: []; delete: [] }>()
const { t } = useI18n()
const status = useStatusStore()
const downloads = useDownloadsStore()
const { loadLeads, leadFor } = useLeads('event')

const root = `/api/events/${props.event.id}`
const tracks = ref<EventTrack[] | null>(null)
const loadError = ref('')
const notice = ref<Notice | null>(null)
const filter = ref<GroupFilter>('all')
const applying = ref(false)
const choosing = ref<EventTrack | null>(null)
const removing = ref<number[] | null>(null)

const say = (text: string) => (notice.value = { tone: 'success', text })
const complain = (cause: unknown) => (notice.value = { tone: 'error', text: describeError(cause) })

async function load() {
  try {
    tracks.value = (await api.get<{ tracks: EventTrack[] }>(root)).tracks
    loadError.value = ''
    if (counts.value.find) await loadLeads()
  } catch (cause) {
    loadError.value = describeError(cause)
  }
}
/** After any change: the event and its line in the list both follow. */
async function refresh(done?: string) {
  if (done) say(done)
  await load()
  emit('changed')
}
/** A failed action always says why. */
async function act(request: () => Promise<unknown>) {
  notice.value = null
  await request().catch(complain)
  await refresh()
}

/** Matching needs no button. It reads the collection with Rekordbox closed, so
    it runs when the event opens and again when Rekordbox quits. */
async function rematch() {
  if (status.rbOpen || !(counts.value.find || counts.value.choose)) return
  try {
    const before = JSON.stringify(counts.value)
    tracks.value = (await api.post<{ tracks: EventTrack[] }>(`${root}/match`)).tracks
    if (JSON.stringify(counts.value) !== before) emit('changed')
  } catch {
    /* silent by design: the tracks keep the state they had */
  }
}
useRefreshOnReturn(async () => {
  await load()
  await pickUpFiles()
  await rematch()
})
watch(
  () => status.rbOpen,
  (open) => open || void rematch(),
)
// each finished download shows at once, here and in the list
watch(
  () => downloads.finished,
  () => void refresh(),
)

const counts = computed(() => countStatuses((tracks.value ?? []).map((track) => track.status)))
const size = computed(() => sizeOf(counts.value))
const summary = computed(() => {
  if (!size.value) return t('events.noTracks')
  const { find, choose, ready } = counts.value
  if (!find && !choose && !ready) return t('events.allInRekordbox', size.value)
  return [
    t('events.tracks', size.value),
    find && t('events.toFind', find),
    choose && t('events.toChoose', choose),
    ready && t('events.toApply', ready),
  ]
    .filter(Boolean)
    .join(', ')
})
const ordered = computed(() => eventTracks(tracks.value ?? [], 'all'))
const visible = computed(() => eventTracks(tracks.value ?? [], filter.value))
const missing = computed(() =>
  (tracks.value ?? []).filter((track) => groupOf(track.status) === 'find').map(leadFor),
)
const body = ref<HTMLElement | null>(null)
const { rowItems, totalSize, measure, rowStyle } = useVirtualRows(() => visible.value, body)

const stateOf = (track: EventTrack) => downloads.states[downloadKey('event', track.id)]
/** A line under the track when its state needs explaining. */
function note(track: EventTrack): string {
  const state = stateOf(track)
  if (groupOf(track.status) === 'find') return acquisitionError(state?.error)
  if (track.duplicates_collection)
    return t('events.fileAlreadyOwned', {
      track:
        trackName({ artist: track.duplicate_artist, title: track.duplicate_title }) ||
        trackName(track),
    })
  return acquisitionDetails(state)
}

function onApplied() {
  applying.value = false
  const n = counts.value.ready
  void refresh(t('events.applied', { n, name: props.event.name }, n))
}
function remove(track: EventTrack) {
  // once written to Rekordbox, taking it out is planned and confirmed first
  if (track.status === 'applied' || track.status === 'removed_upstream') removing.value = [track.id]
  else void act(() => api.delete(`${root}/tracks/${track.id}`))
}
function onRemoved(n: number) {
  removing.value = null
  void refresh(t('events.removed', n))
}
const track = (id: number, verb: 'keep' | 'restore') =>
  act(() => api.post(`${root}/tracks/${id}/${verb}`))

async function refreshPlaylist() {
  await act(async () => {
    const { added, updated, removed } = await api.post<Record<string, number>>(`${root}/refresh`)
    say(
      added || updated || removed
        ? t('events.refreshed', { added, removed })
        : t('events.refreshedNothing'),
    )
  })
}
async function rename(name: string) {
  if (name) await act(() => api.patch(root, { name }))
}

// Files bought elsewhere are dropped in the folder of the event. They are
// picked up when the event opens and when the window comes back, however the
// folder was opened: there is no button to remember.
async function openFolder() {
  if (props.event.staging_dir) await revealInFolder(`${props.event.staging_dir}/audio`)
}
async function pickUpFiles() {
  if (!props.event.staging_dir) return
  try {
    const { claimed } = await api.post<{ claimed: EventTrack[] }>(`${root}/claim`)
    if (claimed.length) await refresh(t('events.filesAdded', claimed.length))
  } catch (cause) {
    complain(cause)
  }
}
const listen = () => window.addEventListener('focus', pickUpFiles)
const unlisten = () => window.removeEventListener('focus', pickUpFiles)
onMounted(listen)
onActivated(listen)
onDeactivated(unlisten)
onBeforeUnmount(unlisten)
</script>

<template>
  <section class="split-detail" :aria-label="event.name">
    <header class="detail-head">
      <div>
        <EditableTitle
          :title="event.name"
          :label="t('events.rename')"
          :locked="event.status !== 'pending'"
          @rename="rename"
        />
        <p class="soft">{{ summary }}</p>
      </div>
      <DownloadAll :entries="missing" @outcome="notice = $event" />
      <button
        v-if="counts.ready"
        class="btn-play"
        :disabled="status.rbOpen"
        @click="applying = true"
      >
        {{ status.rbOpen ? t('status.closeToApply') : t('events.apply', counts.ready) }}
      </button>
      <MenuButton :label="t('common.more')">
        <button v-if="followsPlaylist(event)" role="menuitem" @click="refreshPlaylist">
          {{ t('events.refresh') }}
        </button>
        <button v-if="event.staging_dir" role="menuitem" @click="openFolder">
          {{ t('events.addFiles') }}
        </button>
        <hr />
        <button class="danger" role="menuitem" @click="emit('delete')">
          {{ t('events.delete') }}
        </button>
      </MenuButton>
    </header>

    <NoticeBar :notice="notice" @close="notice = null" />
    <TrackStrip :tones="ordered.map((row) => toneOf(row.status, stateOf(row)))" :label="summary" />
    <AddTracks :event-id="event.id" @added="(n) => refresh(t('events.linksAdded', n))" />

    <div v-if="loadError" class="empty">
      <p role="alert">{{ loadError }}</p>
      <button class="btn-secondary" @click="load">{{ t('common.retry') }}</button>
    </div>
    <div v-else-if="tracks && !tracks.length" class="empty">
      <h2>{{ t('events.emptyTitle') }}</h2>
      <p>{{ t('events.emptyBody') }}</p>
    </div>
    <template v-else-if="tracks">
      <GroupFilters v-model="filter" :counts="counts">
        <button
          v-if="filter === 'left'"
          class="btn-quiet"
          @click="removing = visible.map((row) => row.id)"
        >
          {{ t('events.removeAll', visible.length) }}
        </button>
      </GroupFilters>

      <div class="table">
        <div class="table-body">
          <div ref="body" class="v-rows" :style="{ height: `${totalSize}px` }">
            <div
              v-for="{ item, row } in rowItems"
              :key="row.id"
              :ref="measure"
              class="row hover-reveal"
              :data-index="item.index"
              :style="rowStyle(item)"
            >
              <TrackLight :status="row.status" :download="stateOf(row)" />
              <span class="title-line">
                <span class="cut" :title="row.title ?? ''">{{ row.title || t('track.untitled') }}</span>
                <SpotifyAttributionLink
                  v-if="row.spotify_track_id"
                  kind="track"
                  :spotify-id="row.spotify_track_id"
                />
              </span>
              <span class="cut soft" :title="row.artist ?? ''">{{ row.artist }}</span>
              <span class="dim">{{ formatDuration(row.duration_ms) }}</span>
              <span class="row-actions">
                <!-- in words when there is nothing to press -->
                <span v-if="groupOf(row.status) === 'ready' || isDownloading(stateOf(row))" class="cut soft">
                  {{ stateLabel(row.status, stateOf(row)) }}
                </span>
                <FindActions v-if="groupOf(row.status) === 'find'" :entry="leadFor(row)" @changed="refresh()">
                  <button v-if="row.source_url" role="menuitem" @click="openExternal(row.source_url)">
                    {{ t('events.openSource') }}
                  </button>
                  <hr />
                  <button class="danger" role="menuitem" @click="remove(row)">
                    {{ t('events.remove') }}
                  </button>
                </FindActions>
                <button v-else-if="row.status === 'ignored'" class="btn-secondary" @click="track(row.id, 'restore')">
                  {{ t('events.restore') }}
                </button>
                <template v-else>
                  <button v-if="row.status === 'ambiguous'" class="btn-secondary" @click="choosing = row">
                    {{ t('events.choose') }}
                  </button>
                  <button
                    v-if="row.status === 'removed_upstream'"
                    class="btn-secondary"
                    @click="track(row.id, 'keep')"
                  >
                    {{ t('events.keep') }}
                  </button>
                  <MenuButton :label="t('common.more')">
                    <button v-if="row.status === 'matched'" role="menuitem" @click="choosing = row">
                      {{ t('events.otherVersion') }}
                    </button>
                    <button v-if="row.source_url" role="menuitem" @click="openExternal(row.source_url)">
                      {{ t('events.openSource') }}
                    </button>
                    <button class="danger" role="menuitem" @click="remove(row)">
                      {{ t('events.remove') }}
                    </button>
                  </MenuButton>
                </template>
              </span>
              <span v-if="note(row)" class="row-note">{{ note(row) }}</span>
            </div>
          </div>
        </div>
      </div>
    </template>

    <ApplyEventModal
      v-if="applying"
      :event="event"
      :counts="counts"
      @close="applying = false"
      @applied="onApplied"
    />
    <ChooseVersionModal
      v-if="choosing"
      :track="choosing"
      :path="`${root}/tracks/${choosing.id}`"
      @close="choosing = null"
      @chosen="((choosing = null), refresh())"
    />
    <RemoveTracksModal
      v-if="removing"
      :event="event"
      :track-ids="removing"
      @close="removing = null"
      @removed="onRemoved"
    />
  </section>
</template>

<style scoped>
.row {
  grid-template-columns: 16px minmax(0, 5fr) minmax(0, 3fr) 40px minmax(205px, 3fr);
}
.row > .dim {
  text-align: right;
}
.row-note {
  grid-column: 2 / -1;
  white-space: pre-line;
}
</style>

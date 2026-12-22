<script setup lang="ts">
// One event: its set in order, where each track stands, and the one thing to
// do next. Details open beside the list, which never moves.
import {
  computed,
  nextTick,
  onActivated,
  onBeforeUnmount,
  onDeactivated,
  onMounted,
  ref,
  watch,
} from 'vue'
import { useI18n } from 'vue-i18n'

import { api } from '../api/client'
import type { EventSummary, EventTrack } from '../api/types'
import { acquisitionDetails, acquisitionError } from '../lib/acquisition'
import { formatNight, fromDay } from '../lib/dates'
import { describeError } from '../lib/errors'
import {
  type EventRow,
  LOOKS,
  WORKS,
  type Work,
  type WorkFilter,
  inSet,
  nextAction,
  visibleRows,
  workOf,
} from '../lib/eventWork'
import { countStatuses, eventTracks, followsPlaylist, groupOf } from '../lib/groups'
import { useLeads } from '../lib/leads'
import { useRefreshOnReturn } from '../lib/refresh'
import { formatDuration, trackName } from '../lib/tracks'
import { useVirtualRows } from '../lib/virtualRows'
import { revealInFolder } from '../shell'
import { downloadItem, downloadKey, useDownloadsStore } from '../stores/downloads'
import { usePlaceStore } from '../stores/place'
import { useStatusStore } from '../stores/status'
import AddTracks from './AddTracks.vue'
import ApplyEventModal from './ApplyEventModal.vue'
import EventList from './EventList.vue'
import Icon, { type IconName } from './Icon.vue'
import MenuButton from './MenuButton.vue'
import NoticeBar, { type Notice } from './NoticeBar.vue'
import RemoveTracksModal from './RemoveTracksModal.vue'
import SidePanel from './SidePanel.vue'
import SpotifyAttributionLink from './SpotifyAttributionLink.vue'
import TrackPanel from './TrackPanel.vue'
import TrackStatus from './TrackStatus.vue'
import VersionPanel from './VersionPanel.vue'

const props = defineProps<{ event: EventSummary; events: EventSummary[] }>()
const emit = defineEmits<{ changed: []; delete: []; edit: []; select: [id: number] }>()
const { t } = useI18n()
const status = useStatusStore()
const downloads = useDownloadsStore()
const place = usePlaceStore()
const { loadLeads, leadFor } = useLeads('event')

const id = props.event.id
const root = `/api/events/${id}`
const tracks = ref<EventTrack[] | null>(null)
/** false until what can be downloaded is known: no button before that */
const sorted = ref(false)
const loadError = ref('')
const notice = ref<Notice | null>(null)
const applying = ref(false)
const removing = ref<number[] | null>(null)

const say = (text: string) => (notice.value = { tone: 'success', text })
const complain = (cause: unknown) => (notice.value = { tone: 'error', text: describeError(cause) })

async function load() {
  try {
    const first = !tracks.value
    tracks.value = (await api.get<{ tracks: EventTrack[] }>(root)).tracks
    loadError.value = ''
    if (first) await settle()
    if (counts.value.find) await loadLeads()
    sorted.value = true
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

// --- the rows, and what each of them waits for ------------------------------
const counts = computed(() => countStatuses((tracks.value ?? []).map((track) => track.status)))
const stateOf = (track: EventTrack) => downloads.states[downloadKey('event', track.id)]
const rows = computed<EventRow[]>(() => {
  let n = 0
  return eventTracks(tracks.value ?? []).map((track) => {
    const work = workOf(track, leadFor(track), stateOf(track))
    const row: EventRow = { id: track.id, track, work, n: null }
    if (inSet(row)) row.n = ++n
    return row
  })
})
const size = computed(() => rows.value.filter(inSet).length)
const tally = computed(() => {
  const by: Partial<Record<Work, number>> = {}
  for (const { work } of rows.value) by[work] = (by[work] ?? 0) + 1
  return by
})
const numberOf = (work: Work) => tally.value[work] ?? 0

const view = place.views[id]
const filter = ref<WorkFilter>(view?.filter ?? 'all')
const query = ref(view?.query ?? '')
const visible = computed(() => visibleRows(rows.value, filter.value, query.value))
function showAll() {
  filter.value = 'all'
  query.value = ''
}
// the last track of a group was dealt with: back to the whole set
watch(rows, () => {
  if (filter.value !== 'all' && !numberOf(filter.value)) filter.value = 'all'
})

/** A line under the track when its state needs explaining. */
function note({ track, work }: EventRow): string {
  const state = stateOf(track)
  if (groupOf(track.status) === 'find') return work === 'busy' ? '' : acquisitionError(state?.error)
  if (track.duplicates_collection)
    return t('events.fileAlreadyOwned', {
      track:
        trackName({ artist: track.duplicate_artist, title: track.duplicate_title }) ||
        trackName(track),
    })
  return acquisitionDetails(state)
}

// --- where the user is ------------------------------------------------------
const stage = ref<HTMLElement | null>(null)
const search = ref<HTMLInputElement | null>(null)
const body = ref<HTMLElement | null>(null)
const activeId = ref<number | null>(null)
const active = computed(() => rows.value.find((row) => row.id === activeId.value))
/** The row that Tab reaches: the active one, or the first when it is hidden. */
const reach = computed(() =>
  Math.max(
    0,
    visible.value.findIndex((row) => row.id === activeId.value),
  ),
)
const list = useVirtualRows(() => visible.value, body, () => reach.value)
const { rowItems, totalSize, measure, rowStyle } = list

function go(row: EventRow) {
  activeId.value = row.id
  place.stay(id, row.track)
}
async function focusRow() {
  await nextTick()
  const row = visible.value[reach.value]
  stage.value?.querySelector<HTMLElement>(`[data-id="${row?.id}"]`)?.focus()
}
/** First sight of the set: back to the track one was on, or to the first one
    that waits for something. One that is gone is told, never replaced. */
async function settle() {
  const known = place.trackIn(id, tracks.value ?? [])
  const row = rows.value.find((one) => one.id === known.id)
  const gone = known.gone || (row && !inSet(row) && row.work !== filter.value && row.track.title)
  if (gone) notice.value = { tone: 'info', text: t('events.trackGone', { track: gone }) }
  else {
    const set = rows.value.filter(inSet)
    activeId.value = (row ?? set.find((one) => one.work !== 'applied') ?? set[0])?.id ?? null
  }
  await nextTick()
  if (view?.scroll) list.goTo(view.scroll.id, view.scroll.delta)
  else if (activeId.value !== null) list.goTo(activeId.value)
}
watch([filter, query], async () => {
  await nextTick()
  const el = body.value?.closest('.table-body')
  if (activeId.value === null || !list.goTo(activeId.value)) if (el) el.scrollTop = 0
})
const leave = () =>
  (place.views[id] = { filter: filter.value, query: query.value, scroll: list.place() })
onBeforeUnmount(leave)

// --- the panel beside the list ----------------------------------------------
const panel = ref<'track' | 'version' | 'events' | null>(null)
async function focusPanel() {
  await nextTick()
  stage.value?.querySelector<HTMLElement>('.side-panel')?.focus()
}
/** `keyboard`: Return opens it and goes in; a click leaves the keyboard on
    the list. */
function open(row: EventRow, keyboard = true) {
  if (!visible.value.includes(row)) showAll()
  go(row)
  panel.value = row.work === 'choose' ? 'version' : 'track'
  if (keyboard) void focusPanel()
}
function closePanel() {
  const inside = document.activeElement?.closest('.side-panel')
  panel.value = null
  if (inside) void focusRow()
}
// what the panel was about is not there any more: it closes, and never shows
// another track in its stead
watch(active, (row) => {
  if (!row && panel.value !== 'events') closePanel()
})

function onListKey(event: KeyboardEvent) {
  const last = visible.value.length - 1
  const to = {
    ArrowDown: Math.min(reach.value + 1, last),
    ArrowUp: Math.max(reach.value - 1, 0),
    Home: 0,
    End: last,
  }[event.key]
  if (event.metaKey || event.ctrlKey || event.altKey || last < 0) return
  if (to !== undefined) {
    event.preventDefault()
    panel.value = null
    // Tab may have reached a row that is not the active one yet
    go(visible.value[active.value && visible.value.includes(active.value) ? to : reach.value])
    void focusRow()
  } else if (event.key === 'Enter' && !(event.target as Element).closest('button')) {
    event.preventDefault()
    open(visible.value[reach.value])
  } else if (event.key === 'Escape') {
    if (panel.value) closePanel()
    else if (query.value || filter.value !== 'all') {
      showAll()
      void focusRow()
    }
  }
}
function onSearchKey(event: KeyboardEvent) {
  if (event.key === 'Escape' && query.value) query.value = ''
  else if (['Escape', 'Enter', 'ArrowDown'].includes(event.key)) void focusRow()
  else return
  event.preventDefault()
}
function onFind(event: KeyboardEvent) {
  if (!(event.metaKey || event.ctrlKey) || event.key.toLowerCase() !== 'f') return
  // a dialog is answered or closed first
  if (document.querySelector('[aria-modal="true"]')) return
  event.preventDefault()
  search.value?.focus()
  search.value?.select()
}

// --- the next thing to do ---------------------------------------------------
const next = computed(() => (sorted.value ? nextAction(rows.value) : null))
const nextLabel = computed(() => {
  if (!next.value) return ''
  const { kind, rows: batch } = next.value
  const named = { n: batch.length, title: batch[0].track.title || t('track.untitled') }
  const deezer = batch.every((row) => leadFor(row.track).acquisition?.provider === 'deezer')
  return t(kind === 'get' && deezer ? 'next.getDeezer' : `next.${kind}`, named, batch.length)
})
const NEXT_ICONS: Record<string, IconName> = {
  failed: 'refresh',
  get: 'download',
  choose: 'versions',
  ready: 'review',
  find: 'search',
}
// what a button takes although the filter or the search hides it
const seen = computed(() => new Set(visible.value))
const hiddenOf = (batch: EventRow[]) => batch.filter((row) => !seen.value.has(row)).length
const hiddenNext = computed(() => hiddenOf(next.value?.rows ?? []))
const hiddenReady = computed(() => hiddenOf(rows.value.filter((row) => row.work === 'ready')))
/** The panel already offers it: one button for one thing. */
const inPanel = computed(
  () =>
    (panel.value === 'track' || panel.value === 'version') &&
    next.value?.rows.some((row) => row.id === activeId.value),
)
function doNext() {
  if (!next.value) return
  const { kind, rows: batch } = next.value
  if (kind === 'ready') applying.value = true
  else if (kind === 'get' || kind === 'failed') void download(batch)
  else open(batch[0])
}
async function download(batch: EventRow[]) {
  notice.value = null
  const { ok, failed } = await downloads.run(batch.map((row) => downloadItem(leadFor(row.track))))
  if (failed) notice.value = { tone: 'error', text: t('find.failed', { ok, failed }) }
  else if (ok) say(t('find.downloaded', ok))
}

// --- what else can be done --------------------------------------------------
function onApplied() {
  applying.value = false
  const n = counts.value.ready
  void refresh(t('events.applied', { n, name: props.event.name }, n))
}
/** Links were pasted: they are what one wants to see now. */
async function onAdded(n: number) {
  const known = new Set(tracks.value?.map((track) => track.id))
  await refresh(t('events.linksAdded', n))
  const added = rows.value.find((row) => !known.has(row.id))
  if (!added || panel.value) return
  showAll()
  go(added)
  await nextTick()
  list.goTo(added.id)
}
function onChosen() {
  closePanel()
  void refresh()
}
function remove({ track }: EventRow) {
  // once written to Rekordbox, taking it out is planned and confirmed first
  if (track.status === 'applied' || track.status === 'removed_upstream') removing.value = [track.id]
  else void act(() => api.delete(`${root}/tracks/${track.id}`))
}
function onRemoved(n: number) {
  removing.value = null
  void refresh(t('events.removed', n))
}
function decide(row: EventRow, verb: 'keep' | 'restore') {
  closePanel()
  void act(() => api.post(`${root}/tracks/${row.id}/${verb}`))
}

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
const pin = () => act(() => api.patch(root, { pinned: !props.event.pinned }))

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
function listen() {
  window.addEventListener('focus', pickUpFiles)
  window.addEventListener('keydown', onFind)
}
function unlisten() {
  window.removeEventListener('focus', pickUpFiles)
  window.removeEventListener('keydown', onFind)
}
onMounted(listen)
onActivated(listen)
onDeactivated(unlisten)
onBeforeUnmount(unlisten)
</script>

<template>
  <section ref="stage" class="event" :aria-label="event.name">
    <div class="split-detail stage">
      <header class="detail-head">
        <div>
          <h1>
            <span class="cut" :title="event.name">{{ event.name }}</span>
            <!-- a small window hides the list while a panel is open -->
            <button
              class="btn-icon switch"
              :aria-label="t('events.switch')"
              :title="t('events.switch')"
              @click="((panel = 'events'), focusPanel())"
            >
              <Icon name="chevron" />
            </button>
          </h1>
          <p class="soft cut">
            {{ event.held_on ? formatNight(fromDay(event.held_on)) : t('events.noDate') }} ·
            {{ t(followsPlaylist(event) ? 'events.fromSpotify' : 'events.byHand') }}
          </p>
        </div>
        <MenuButton :label="t('common.more')">
          <button role="menuitem" @click="pin">
            {{ t(event.pinned ? 'events.unpin' : 'events.pin') }}
          </button>
          <button role="menuitem" @click="emit('edit')">{{ t('events.edit') }}</button>
          <hr />
          <button v-if="followsPlaylist(event)" role="menuitem" @click="refreshPlaylist">
            {{ t('events.refresh') }}
          </button>
          <button v-if="event.staging_dir" role="menuitem" @click="openFolder">
            {{ t('events.addFiles') }}
          </button>
          <button
            v-if="counts.ready && next?.kind !== 'ready'"
            role="menuitem"
            @click="applying = true"
          >
            {{ t('next.ready', counts.ready) }}
          </button>
          <hr />
          <button class="danger" role="menuitem" @click="emit('delete')">
            {{ t('events.delete') }}
          </button>
        </MenuButton>
      </header>

      <div v-if="size || rows.length" class="meter" role="group" :aria-label="t('work.label')">
        <span class="figures dim">
          <b>{{ numberOf('applied') }}</b> / {{ t('events.appliedOf', size) }}
        </span>
        <template v-for="work in WORKS" :key="work">
          <button
            v-if="numberOf(work)"
            class="filter"
            :class="LOOKS[work][1]"
            :aria-pressed="filter === work"
            @click="filter = filter === work ? 'all' : work"
          >
            <Icon :name="LOOKS[work][0]" />{{ t(`work.count.${work}`, numberOf(work)) }}
          </button>
        </template>
        <button v-if="filter !== 'all'" class="filter" @click="filter = 'all'">
          <Icon name="close" />{{ t('work.all') }}
        </button>
        <template v-if="filter === 'left'">
          <span class="spacer" />
          <button class="btn-quiet" @click="removing = visible.map((row) => row.id)">
            {{ t('events.removeAll', visible.length) }}
          </button>
        </template>
      </div>

      <AddTracks :event-id="event.id" @added="onAdded">
        <span v-if="rows.length" class="icon-field search">
          <Icon name="search" />
          <input
            ref="search"
            v-model="query"
            type="search"
            autocomplete="off"
            :spellcheck="false"
            :placeholder="t('events.search')"
            :aria-label="t('events.searchLabel')"
            aria-keyshortcuts="Meta+F"
            @keydown="onSearchKey"
          />
        </span>
      </AddTracks>

      <div v-if="loadError" class="empty">
        <p role="alert">{{ loadError }}</p>
        <button class="btn-secondary" @click="load">{{ t('common.retry') }}</button>
      </div>
      <p v-else-if="!tracks" class="empty" role="status">{{ t('common.loading') }}</p>
      <div v-else-if="!rows.length" class="empty">
        <h2>{{ t('events.emptyTitle') }}</h2>
        <p>{{ t('events.emptyBody') }}</p>
      </div>
      <div v-else class="table">
        <div
          class="table-body"
          role="grid"
          :aria-label="t('events.tracksOf', { name: event.name })"
          :aria-rowcount="visible.length + 1"
          @keydown="onListKey"
        >
          <div class="table-head" role="row" aria-rowindex="1">
            <span role="columnheader" :aria-label="t('trackPanel.place')">#</span>
            <span role="columnheader">{{ t('events.column.title') }}</span>
            <span role="columnheader" class="artist">{{ t('events.column.artist') }}</span>
            <span role="columnheader" class="end">{{ t('trackPanel.duration') }}</span>
            <span role="columnheader" class="end">{{ t('trackPanel.state') }}</span>
          </div>
          <div ref="body" class="v-rows" role="rowgroup" :style="{ height: `${totalSize}px` }">
            <div
              v-for="{ item, row } in rowItems"
              :key="row.id"
              :ref="measure"
              class="row hover-reveal"
              role="row"
              :tabindex="item.index === reach ? 0 : -1"
              :aria-rowindex="item.index + 2"
              :aria-selected="row.id === activeId"
              :data-index="item.index"
              :data-id="row.id"
              :data-selected="row.id === activeId"
              :style="rowStyle(item)"
              @click="open(row, false)"
            >
              <span role="gridcell" class="n dim">{{ row.n }}</span>
              <span role="gridcell" class="track">
                <span class="cover" aria-hidden="true"><Icon name="note" /></span>
                <span class="names">
                  <span class="title-line">
                    <span class="cut name" :title="row.track.title ?? ''">
                      {{ row.track.title || t('track.untitled') }}
                    </span>
                    <SpotifyAttributionLink
                      v-if="row.track.spotify_track_id"
                      kind="track"
                      :spotify-id="row.track.spotify_track_id"
                      :tabindex="row.id === activeId ? 0 : -1"
                    />
                  </span>
                  <span class="artist-under cut dim">{{ row.track.artist }}</span>
                </span>
              </span>
              <span role="gridcell" class="artist cut dim" :title="row.track.artist ?? ''">
                {{ row.track.artist }}
              </span>
              <span role="gridcell" class="end dim">{{ formatDuration(row.track.duration_ms) }}</span>
              <span role="gridcell">
                <TrackStatus
                  :work="row.work"
                  :status="row.track.status"
                  :download="stateOf(row.track)"
                  :provider="leadFor(row.track).acquisition?.provider"
                />
              </span>
              <span v-if="note(row)" role="gridcell" class="row-note">{{ note(row) }}</span>
            </div>
          </div>
          <div v-if="!visible.length" class="empty none">
            <h2>{{ t('events.noMatch') }}</h2>
            <button class="btn-secondary" @click="showAll">{{ t('events.showAll', size) }}</button>
          </div>
        </div>
      </div>

      <NoticeBar class="outcome" :notice="notice" @close="notice = null" />
      <footer v-if="rows.length && !inPanel" class="next">
        <span class="dim">{{ t('next.scope') }}</span>
        <span class="spacer" />
        <template v-if="next">
          <span v-if="hiddenNext" class="cue">
            {{ t('next.hidden', hiddenNext) }}
          </span>
          <button
            :class="panel ? 'btn-secondary' : 'btn-primary'"
            :title="nextLabel"
            @click="doNext"
          >
            <Icon :name="NEXT_ICONS[next.kind]" /><span class="cut">{{ nextLabel }}</span>
          </button>
        </template>
        <span v-else-if="numberOf('busy')" class="fetch" role="status">
          {{ t('next.busy', numberOf('busy')) }}
        </span>
        <span v-else-if="sorted && size && numberOf('applied') === size" class="done play">
          <Icon name="ready" />{{ t('events.everythingApplied') }}
        </span>
      </footer>
    </div>

    <SidePanel v-if="panel === 'events'" :title="t('events.mine')" @close="closePanel">
      <EventList :events="events" :selected-id="event.id" @select="emit('select', $event)" />
    </SidePanel>
    <VersionPanel
      v-else-if="panel === 'version' && active"
      :key="`version-${active.id}`"
      :event="event"
      :row="active"
      @close="closePanel"
      @chosen="onChosen"
    />
    <TrackPanel
      v-else-if="panel === 'track' && active"
      :key="active.id"
      :row="active"
      :lead="leadFor(active.track)"
      :download="stateOf(active.track)"
      :note="note(active)"
      :ready="counts.ready"
      :hidden="hiddenReady"
      @close="closePanel"
      @changed="refresh()"
      @review="applying = true"
      @version="((panel = 'version'), focusPanel())"
      @keep="decide(active, 'keep')"
      @restore="decide(active, 'restore')"
      @remove="remove(active)"
    />

    <ApplyEventModal
      v-if="applying"
      :event="event"
      :counts="counts"
      @close="applying = false"
      @applied="onApplied"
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
.event {
  display: flex;
  min-width: 0;
  min-height: 0;
}
.stage {
  flex: 1;
  container-type: inline-size;
}
.detail-head {
  padding-bottom: 6px;
}
h1 {
  display: flex;
  align-items: center;
  gap: 4px;
  font-size: 25px;
  letter-spacing: -0.02em;
}
.switch {
  display: none;
}
@media (max-width: 1100px) {
  .event:has(.side-panel) .switch {
    display: inline-flex;
  }
}

.meter {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 2px 6px;
  min-height: 28px;
  padding: 0 20px 8px;
}
.figures {
  margin-right: 6px;
}
.figures b {
  color: var(--text);
  font-weight: 600;
}
/* the colour is the one of the rows it shows */
.meter .cue {
  color: var(--cue);
}
.meter .fetch {
  color: var(--fetch);
}
.meter .stop {
  color: var(--stop);
}
.meter .play {
  color: var(--play);
}
.search {
  flex: 0 1 210px;
}

/* the state is a word: it keeps its place, the names share the rest */
.table-head,
.row {
  grid-template-columns: 26px minmax(0, 1.9fr) minmax(0, 1fr) 58px 151px;
  column-gap: 12px;
}
.table-body {
  scroll-padding-top: 28px;
}
.row {
  cursor: default;
}
.row[data-selected='true'] {
  box-shadow: inset 3px 0 var(--play);
}
.row:focus-visible {
  outline-offset: -2px;
}
.end {
  text-align: right;
}
.track {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}
.cover {
  display: flex;
  flex: none;
  align-items: center;
  justify-content: center;
  width: 30px;
  height: 30px;
  border-radius: 4px;
  background: var(--bg-high);
  color: var(--text-dim);
}
.names {
  flex: 1;
  min-width: 0;
}
.name {
  font-weight: 550;
}
.artist-under {
  display: none;
}
.row-note {
  grid-column: 2 / -1;
  white-space: pre-line;
}
.none {
  margin-top: 48px;
}
@container (max-width: 670px) {
  .table-head,
  .row {
    grid-template-columns: 23px minmax(0, 1fr) 44px 136px;
  }
  .artist {
    display: none;
  }
  .artist-under {
    display: block;
    margin-top: -4px;
    font-size: var(--size-small);
    line-height: 15px;
  }
  .title-line :deep(.spotify-attribution) {
    height: 20px;
  }
}

/* above the bar, never above the list: no row moves under the pointer */
.outcome {
  margin: 0;
}
.next {
  display: flex;
  align-items: center;
  gap: 12px;
  min-height: 56px;
  padding: 9px 20px;
  border-top: 1px solid var(--line);
  background: var(--bg-raised);
}
.next button {
  flex: 0 1 auto;
  min-width: 0;
  min-height: 36px;
  padding: 0 16px;
}
.next .dim,
.next .cue {
  white-space: nowrap;
}
.done {
  display: flex;
  align-items: center;
  gap: 7px;
}
</style>

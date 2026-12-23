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
import type { EventSummary, EventTrack, PlaylistChange, PlaylistRefresh, UnlistedFile } from '../api/types'
import { acquisitionDetails, acquisitionError, otherJobs } from '../lib/acquisition'
import { formatNight, fromDay } from '../lib/dates'
import { describeError } from '../lib/errors'
import {
  type EventRow,
  LOOKS,
  WORKS,
  type Work,
  type WorkFilter,
  downloadsOf,
  inSet,
  nextAction,
  removable,
  shownAs,
  visibleRows,
  workOf,
} from '../lib/eventWork'
import { countStatuses, eventTracks, followsPlaylist, groupOf } from '../lib/groups'
import { useLeads } from '../lib/leads'
import { useRefreshOnReturn } from '../lib/refresh'
import { fileName, formatDuration, trackName } from '../lib/tracks'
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
import QueuePanel from './QueuePanel.vue'
import RemoveTracksModal from './RemoveTracksModal.vue'
import SidePanel from './SidePanel.vue'
import SpotifyAttributionLink from './SpotifyAttributionLink.vue'
import TrackPanel from './TrackPanel.vue'
import TrackSleeve from './TrackSleeve.vue'
import TrackStatus from './TrackStatus.vue'
import VersionPanel from './VersionPanel.vue'

const props = defineProps<{ event: EventSummary; events: EventSummary[] }>()
const emit = defineEmits<{ changed: []; checked: []; delete: []; edit: []; select: [id: number] }>()
const { t } = useI18n()
const status = useStatusStore()
const downloads = useDownloadsStore()
const place = usePlaceStore()
const { loadLeads, leadFor } = useLeads('event')

const id = props.event.id
const root = `/api/events/${id}`
const tracks = ref<EventTrack[] | null>(null)
/** false until what can be downloaded is known: no button before that */
const loaded = ref(false)
const loadError = ref('')
const notice = ref<Notice | null>(null)
const applying = ref(false)
const removing = ref<number[] | null>(null)
/** its deletion was cut short: Rekordbox may have let go of its tracks, so the
    only thing left to do with it is to finish */
const unfinished = computed(() => Boolean(props.event.delete_phase))

const say = (text: string) => (notice.value = { tone: 'success', text })
const complain = (cause: unknown) => (notice.value = { tone: 'error', text: describeError(cause) })

let settled = false
async function load() {
  try {
    const before = tracks.value ?? []
    tracks.value = (await api.get<{ tracks: EventTrack[] }>(root)).tracks
    // the engine can give the number of a track that is gone to the next one:
    // it must not inherit a failed download or a ticked version
    const here = new Set(tracks.value.map((track) => track.id))
    for (const { id: trackId } of before)
      if (!here.has(trackId)) {
        ticked.delete(trackId)
        changes.value.delete(trackId)
        picked.value?.delete(trackId)
        downloads.forget(downloadKey('event', trackId))
      }
    loadError.value = ''
    // The leads can take seconds: the list must not move under the user once
    // they are there. Only a filter that sorts by them has to wait.
    if (!settled && !BY_LEADS.includes(filter.value)) {
      settled = true
      await settle()
    }
    if (counts.value.find) await loadLeads()
    loaded.value = true
    if (!settled) {
      settled = true
      await settle()
    }
  } catch (cause) {
    // the error replaces the list, which starts again from its top
    if (!loaded.value) settled = false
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
  await lookUnlisted() // the file it leaves behind is named
}

/** Matching needs no button. It reads the collection with Rekordbox closed, so
    it runs when the event opens and again when Rekordbox quits. */
async function rematch() {
  if (unfinished.value || status.rbOpen || status.recoveryPending || !(counts.value.find || counts.value.choose)) return
  // without its drive, every track would be taken for missing
  if (status.unavailablePaths.length) return
  try {
    const before = JSON.stringify(counts.value)
    tracks.value = (await api.post<{ tracks: EventTrack[] }>(`${root}/match`)).tracks
    if (JSON.stringify(counts.value) !== before) emit('changed')
  } catch {
    /* silent by design: the tracks keep the state they had */
  }
}
useRefreshOnReturn(async () => {
  void downloads.resume()
  await load()
  await pickUpFiles()
  await rematch()
  emit('checked')
})
// Rekordbox quits, or the drive is back: this event, then the others
watch(
  () => status.rbOpen || status.unavailablePaths.length > 0,
  (blocked) => blocked || void rematch().then(() => emit('checked')),
)
// each finished download shows at once, here and in the list
watch(
  () => downloads.finished,
  () => void refresh(),
)

// --- the rows, and what each of them waits for ------------------------------
const counts = computed(() => countStatuses((tracks.value ?? []).map((track) => track.status)))
const stateOf = (track: EventTrack) => downloads.states[downloadKey('event', track.id)]
/** sent when the engine stopped: neither ready nor applied until it is checked */
const uncertain = computed(() => {
  const { recovery, recoveryPending } = status
  return new Set(recoveryPending && recovery?.event_id === id ? recovery.track_ids : [])
})
const rows = computed<EventRow[]>(() => {
  let n = 0
  return eventTracks(tracks.value ?? []).map((track) => {
    const lead = groupOf(track.status) === 'find' ? leadFor(track) : undefined
    const work = uncertain.value.has(track.id) ? 'unknown' : workOf(track, lead, lead && stateOf(track))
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
const BY_LEADS: WorkFilter[] = ['failed', 'busy', 'get', 'find']
/** what the last reading of the playlist moved, until the next one */
const changes = ref(new Map((view?.changes ?? []).map((one) => [one.track_id, one])))
const changed = computed(() => rows.value.filter((row) => changes.value.has(row.id)))
const visible = computed(() => visibleRows(rows.value, filter.value, query.value, changes.value))
function showAll() {
  filter.value = 'all'
  query.value = ''
}
// the last track of a group was dealt with: back to the whole set
watch([rows, loaded], () => {
  if (!loaded.value) return
  const { value } = filter
  if (value !== 'all' && !(value === 'changes' ? changed.value.length : numberOf(value))) filter.value = 'all'
})

/** A line under the track when its state needs explaining. */
function note(row: EventRow): string {
  const change = filter.value === 'changes' ? changeNote(row.track, changes.value.get(row.id)) : ''
  return [change, stateNote(row)].filter(Boolean).join('\n')
}
function changeNote(track: EventTrack, change?: PlaylistChange): string {
  if (!change) return ''
  const was = change.was && trackName(change.was)
  // gone from the playlist, and from nowhere else
  if (change.kind === 'removed' && track.status === 'removed_upstream')
    return t(track.prior_status === 'applied' ? 'events.change.stillApplied' : 'events.change.removed')
  if (change.kind === 'removed') return t('events.change.kept')
  return [
    change.kind === 'updated' && was ? '' : t(`events.change.${change.kind}`),
    was && t('events.change.was', { name: was }),
  ].filter(Boolean).join(' ')
}
function stateNote({ track, work }: EventRow): string {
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
  if (!row) return search.value?.focus()
  stage.value?.querySelector<HTMLElement>(`[data-id="${row.id}"]`)?.focus()
}
/** First sight of the set: back to the track one was on, or to the first one
    that waits for something. One that is gone is told, never replaced. */
async function settle() {
  const known = place.trackIn(id, tracks.value ?? [])
  const row = rows.value.find((one) => one.id === known.id)
  if (known.gone) {
    notice.value = { tone: 'info', text: t('events.trackGone', { track: known.gone }) }
    place.stay(id, null)
  } else if (row) {
    if (inSet(row) || row.work === filter.value) activeId.value = row.id
  } else {
    const first = rows.value.find((one) => inSet(one) && one.work !== 'applied')
    activeId.value = (first ?? rows.value.find(inSet))?.id ?? null
  }
  await nextTick()
  if (view?.scroll && list.goTo(view.scroll.id, view.scroll.delta)) return
  if (activeId.value !== null) list.goTo(activeId.value)
}
watch([filter, query], async () => {
  await nextTick()
  const el = body.value?.closest('.table-body')
  if (el && (activeId.value === null || !list.goTo(activeId.value))) el.scrollTop = 0
})
onBeforeUnmount(() => {
  if (loaded.value && place.events[id])
    place.views[id] = {
      filter: filter.value,
      query: query.value,
      scroll: list.place(),
      changes: [...changes.value.values()],
    }
})

// --- the panel beside the list ----------------------------------------------
const panel = ref<'track' | 'version' | 'events' | 'queue' | 'files' | null>(null)
/** the panels that are not about one track */
const apart = computed(() => ['events', 'queue', 'files'].includes(panel.value ?? ''))
/** the comparison left to look at the queue */
const back = ref<number | null>(null)
/** closing the queue goes back there, unless one moved to another track */
const returning = computed(() => back.value !== null && back.value === activeId.value)
/** versions ticked and not linked yet, by track. Gone with the event: a choice
    is never carried further than where it was made. */
const ticked = new Map<number, string>()
function tick(trackId: number, contentId: string | null) {
  if (contentId) ticked.set(trackId, contentId)
  else ticked.delete(trackId)
}
const queued = computed(() => downloadsOf(rows.value, stateOf))
const hasQueue = computed(
  () => queued.value.length > 0 || otherJobs(Object.values(downloads.jobs), id).length > 0,
)
function openQueue() {
  if (panel.value !== 'queue') back.value = panel.value === 'version' ? activeId.value : null
  panel.value = 'queue'
  void focusPanel()
}
async function focusPanel() {
  await nextTick()
  stage.value?.querySelector<HTMLElement>('.side-panel')?.focus({ preventScroll: true })
}
/** `keyboard`: Return opens it and goes in; a click leaves the keyboard on
    the list. */
function open(row: EventRow, keyboard = true) {
  if (!visible.value.includes(row)) showAll()
  go(row)
  panel.value = row.work === 'choose' ? 'version' : 'track'
  if (keyboard) {
    void focusPanel()
    void nextTick(() => {
      const el = stage.value?.querySelector<HTMLElement>(`[data-id="${row.id}"]`)
      const bounds = body.value?.parentElement?.getBoundingClientRect()
      const rect = el?.getBoundingClientRect()
      const header = body.value?.previousElementSibling?.getBoundingClientRect()
      if (bounds && (!rect || rect.top < (header?.bottom ?? bounds.top) || rect.bottom > bounds.bottom))
        list.goTo(row.id)
    })
  }
}
function closePanel() {
  const inside = document.activeElement?.closest('.side-panel')
  if (panel.value === 'queue' && returning.value) {
    panel.value = 'version'
    return void focusPanel()
  }
  panel.value = null
  // Disabling the submit button during a write can move focus to the body.
  if (inside || (document.activeElement === document.body && stage.value?.isConnected))
    void focusRow()
}
// what the panel was about is not there any more: it closes, and never shows
// another track in its stead
watch(active, (row, previous) => {
  if (previous && (!row || (row.id === previous.id && place.trackIn(id, [row.track]).gone))) {
    activeId.value = null
    place.stay(id, null)
    if (!apart.value) closePanel()
    return
  }
  if (apart.value) return
  if (panel.value === 'version' && row && previous?.id === row.id &&
    (row.track.status !== previous.track.status || row.track.content_id !== previous.track.content_id))
    closePanel()
})

// --- choosing tracks to take out -------------------------------------------
/** ids ticked, kept whatever the filter and the search show; null = not
    choosing */
const picked = ref<Set<number> | null>(null)
const pickedRows = computed(() => rows.value.filter((row) => picked.value?.has(row.id) && removable(row)))
const pickable = computed(() => visible.value.filter((row) => removable(row) && !picked.value?.has(row.id)))
function startPicking() {
  panel.value = null
  picked.value = new Set()
  void focusRow()
}
/** The button goes away with the last track to tick: the keyboard is put back
    in the list instead of being lost. */
function pickShown() {
  picked.value = new Set([...(picked.value ?? []), ...pickable.value.map((row) => row.id)])
  void focusRow()
}
function stopPicking() {
  picked.value = null
  void focusRow()
}
function pick(row: EventRow) {
  go(row)
  if (!removable(row) || !picked.value) return
  if (!picked.value.delete(row.id)) picked.value.add(row.id)
}

function chooseEvent(eventId: number) {
  panel.value = null
  emit('select', eventId)
}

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
    if (panel.value !== 'queue') panel.value = null
    go(visible.value[to])
    void focusRow()
  } else if (picked.value && [' ', 'Enter'].includes(event.key)) {
    event.preventDefault()
    pick(visible.value[reach.value])
  } else if (event.key === 'Enter' && !(event.target as Element).closest('button')) {
    event.preventDefault()
    open(visible.value[reach.value])
  } else if (event.key === 'Escape') {
    if (panel.value) closePanel()
    else if (picked.value) stopPicking()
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
const next = computed(() =>
  loaded.value && !loadError.value && !status.recoveryPending && !unfinished.value ? nextAction(rows.value) : null,
)
const nextLabel = computed(() => {
  if (!next.value) return ''
  const { kind, rows: batch } = next.value
  const named = { n: batch.length, title: batch[0].track.title || t('track.untitled') }
  const deezer = kind === 'get' && batch.every((row) => leadFor(row.track).acquisition?.provider === 'deezer')
  return t(deezer ? 'next.getDeezer' : `next.${kind}`, named, batch.length)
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
const left = computed(() => rows.value.filter((row) => row.work === 'left'))
const hiddenReady = computed(() => hiddenOf(rows.value.filter((row) => row.work === 'ready')))
/** The panel already offers it: one button for one thing. */
const inPanel = computed(() => {
  const action = next.value
  if (panel.value === 'queue')
    return action?.kind === 'failed' || (returning.value && action?.rows[0].id === back.value)
  if (!action || !panel.value || apart.value) return false
  if (panel.value === 'track' && action.kind !== 'ready' && action.rows.length > 1) return false
  return action.rows.some((row) => row.id === activeId.value)
})
function doNext() {
  if (!next.value) return
  const { kind, rows: batch } = next.value
  if (kind === 'ready') applying.value = true
  else if (kind === 'get' || kind === 'failed') void download(batch)
  else open(batch[0])
}
async function download(batch: EventRow[]) {
  notice.value = null
  // where one follows it, unless something else is being looked at
  if (!panel.value || panel.value === 'queue') openQueue()
  const { ok, failed } = await downloads.run(batch.map((row) => downloadItem(leadFor(row.track))))
  if (failed) notice.value = { tone: 'error', text: t('find.failed', { ok, failed }) }
  else if (ok) say(t('find.downloaded', ok))
}

// --- what else can be done --------------------------------------------------
async function onApplied(n: number, ids: number[]) {
  applying.value = false
  const text = n ? t('events.applied', { n, name: props.event.name }, n) : t('apply.noChanges')
  if (n === ids.length) say(text)
  await refresh()
  // the engine writes all or nothing: were it otherwise, each title is named
  if (n !== ids.length) {
    const out = rows.value.filter((row) => ids.includes(row.id) && row.work !== 'applied')
    const titles = out.map((row) => row.track.title || t('track.untitled')).join(', ')
    notice.value = { tone: 'info', text: `${text} ${t('apply.notApplied', { titles })}` }
  }
  await lookUnlisted()
}
/** Links were pasted: the first of them is what one wants to see now. It came
    in as the last of the list: those after it, or a playlist that asks which
    tracks to take, would push it out of sight. It is brought back, unless the
    user scrolled, searched or opened something since. */
let arrived: { id: number; top: number } | null = null
async function keepInSight() {
  const scroller = body.value?.closest('.table-body')
  if (!arrived || !scroller || panel.value) return
  if (activeId.value !== arrived.id || scroller.scrollTop !== arrived.top) return void (arrived = null)
  await nextTick()
  if (!arrived) return
  list.goTo(arrived.id)
  arrived.top = scroller.scrollTop
}
watch(list.height, keepInSight)
async function onAdded(n: number, first: boolean) {
  const known = new Set(tracks.value?.map((track) => track.id))
  if (first) arrived = null
  // at once, not after the leads: they can take seconds, and the user goes on
  const stop = watch(tracks, () => {
    const added = rows.value.find((row) => !known.has(row.id))
    if (!added) return
    stop()
    if (!first || panel.value) return
    showAll()
    go(added)
    void nextTick(() => {
      list.goTo(added.id)
      arrived = { id: added.id, top: body.value?.closest('.table-body')?.scrollTop ?? 0 }
    })
  })
  await refresh(t('events.linksAdded', n))
  stop()
  await keepInSight()
}
function onChosen(trackId: number) {
  ticked.delete(trackId)
  if (!stage.value) return
  if (panel.value === 'version' && activeId.value === trackId) closePanel()
  void refresh().then(() => {
    const track = tracks.value?.find((one) => one.id === trackId)
    // none of the versions: a file of its own in the folder can serve instead
    return track?.status === 'missing' ? pickUpFiles() : lookUnlisted()
  })
}
function remove({ track }: EventRow) {
  // once written to Rekordbox, taking it out is planned and confirmed first
  if (track.status === 'applied' || track.status === 'removed_upstream') removing.value = [track.id]
  else void act(() => api.delete(`${root}/tracks/${track.id}`))
}
function onRemoved(n: number, kept: number) {
  removing.value = null
  picked.value = null
  const text = [t('events.removed', n), kept && t('events.filesKept', kept)].filter(Boolean).join(' ')
  void refresh(text).then(lookUnlisted)
}
/** The engine stopped answering, or the write was cut: the list says what is
    known, and the diagnosis what is not. */
function onInterrupted() {
  removing.value = null
  picked.value = null
  status.diagnosing = status.recovery !== null
  void refresh().then(lookUnlisted)
}
/** Checked again by the engine: a file something uses since is not taken. */
async function trashUnlisted() {
  const files = unlisted.value
  await act(async () => {
    const done = await api.post<{ removed_files: string[]; permanently: boolean }>(
      `${root}/unlisted/trash`, { files })
    say(t(done.permanently ? 'events.unlistedErased' : 'events.unlistedTrashed', done.removed_files.length))
  })
}
function decide(row: EventRow, verb: 'keep' | 'restore') {
  closePanel()
  void act(() => api.post(`${root}/tracks/${row.id}/${verb}`))
}

async function refreshPlaylist() {
  let read = false
  await act(async () => {
    const told = await api.post<PlaylistRefresh>(`${root}/refresh`)
    read = true
    changes.value = new Map(told.changes.map((one) => [one.track_id, one]))
    const parts = (['added', 'updated', 'returned', 'removed'] as const).flatMap((kind) => {
      const n = told.changes.filter((one) => one.kind === kind).length
      return n ? [t(`events.refreshedParts.${kind}`, n)] : []
    })
    say(
      [
        parts.length ? t('events.refreshed', { changes: parts.join(', ') }) : t('events.refreshedNothing'),
        told.set_aside && t('events.refreshedAside', told.set_aside),
      ].filter(Boolean).join(' '),
    )
  })
  // the rows are there now: straight to what moved, unless nothing was read
  if (read && changed.value.length) {
    query.value = ''
    filter.value = 'changes'
  }
}
async function pin() {
  notice.value = null
  await api.patch(root, { pinned: !props.event.pinned }).catch(complain)
  emit('changed')
}

// Files bought elsewhere are dropped in the folder of the event. They are
// picked up when the event opens and when the window comes back, however the
// folder was opened: there is no button to remember.
async function openFolder() {
  if (props.event.staging_dir) await revealInFolder(`${props.event.staging_dir}/audio`)
}
/** files of the folder that no track uses any more: kept, and never hidden */
const unlisted = ref<UnlistedFile[]>([])
/** Reads only, unlike `pickUpFiles`: cheap enough to follow each action. */
async function lookUnlisted() {
  if (!props.event.staging_dir) return
  try {
    const { unlisted: files = [] } = await api.get<{ unlisted?: UnlistedFile[] }>(`${root}/unlisted`)
    unlisted.value = files
    if (!files.length && panel.value === 'files') closePanel()
  } catch {
    /* what is known stays on screen, and is asked again on return */
  }
}
async function pickUpFiles() {
  if (props.event.staging_dir && !status.recoveryPending && !unfinished.value) {
    try {
      const { claimed } = await api.post<{ claimed: EventTrack[] }>(`${root}/claim`)
      if (claimed.length) await refresh(t('events.filesAdded', claimed.length))
    } catch (cause) {
      complain(cause)
    }
  }
  await lookUnlisted()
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
        <button v-if="hasQueue" class="btn-quiet queue" :aria-pressed="panel === 'queue'" @click="openQueue">
          <Icon name="download" />{{ t('queue.title') }}
        </button>
        <MenuButton :label="t('common.more')">
          <template v-if="!unfinished">
            <button role="menuitem" :disabled="status.recoveryPending" @click="pin">
              {{ t(event.pinned ? 'events.unpin' : 'events.pin') }}
            </button>
            <button role="menuitem" :disabled="status.recoveryPending" @click="emit('edit')">{{ t('events.edit') }}</button>
            <hr />
          </template>
          <button v-if="followsPlaylist(event) && !unfinished" role="menuitem" :disabled="status.recoveryPending" @click="refreshPlaylist">
            {{ t('events.refresh') }}
          </button>
          <button v-if="event.staging_dir && !unfinished" role="menuitem" @click="openFolder">
            {{ t('events.addFiles') }}
          </button>
          <button
            v-if="!unfinished && counts.ready && next?.kind !== 'ready' && !numberOf('busy') && !loadError && !status.recoveryPending"
            role="menuitem"
            @click="applying = true"
          >
            {{ t('next.ready', counts.ready) }}
          </button>
          <hr v-if="!unfinished" />
          <button
            v-if="rows.some(removable) && !unfinished"
            role="menuitem"
            :disabled="status.recoveryPending"
            @click="startPicking"
          >
            {{ t('events.pickToRemove') }}
          </button>
          <button class="danger" role="menuitem" :disabled="status.recoveryPending" @click="emit('delete')">
            {{ t('events.delete') }}
          </button>
        </MenuButton>
      </header>

      <div v-if="!unfinished && (rows.length || unlisted.length)" class="meter" role="group" :aria-label="t('work.label')">
        <button
          v-if="size"
          class="filter figures dim"
          :disabled="!numberOf('applied')"
          :aria-pressed="filter === 'applied'"
          @click="filter = filter === 'applied' ? 'all' : 'applied'"
        >
          <span class="progress" aria-hidden="true">
            <span :style="{ width: `${100 * numberOf('applied') / size}%` }" />
          </span>
          <b>{{ numberOf('applied') }}</b> / {{ t('events.appliedOf', size) }}
        </button>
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
        <button
          v-if="changed.length"
          class="filter play"
          :aria-pressed="filter === 'changes'"
          @click="filter = filter === 'changes' ? 'all' : 'changes'"
        >
          <Icon name="refresh" />{{ t('work.count.changes', changed.length) }}
        </button>
        <button v-if="filter !== 'all'" class="filter" @click="filter = 'all'">
          <Icon name="close" />{{ t('work.all') }}
        </button>
        <button
          v-if="unlisted.length"
          class="filter dim"
          :aria-expanded="panel === 'files'"
          @click="((panel = 'files'), focusPanel())"
        >
          <Icon name="alert" />{{ t('events.unlisted', unlisted.length) }}
        </button>
        <template v-if="filter === 'left' && !picked">
          <span class="spacer" />
          <button class="btn-quiet" :disabled="status.recoveryPending" @click="removing = left.map((row) => row.id)">
            {{ t('events.removeAll', left.length) }}
            <span v-if="hiddenOf(left)" class="cue">{{ t('next.hidden', hiddenOf(left)) }}</span>
          </button>
        </template>
      </div>

      <AddTracks v-if="!unfinished" :event-id="event.id" @added="onAdded">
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

      <div v-if="unfinished" class="empty">
        <h2>{{ t('events.unfinished') }}</h2>
        <p>{{ t('events.unfinishedBody') }}</p>
        <button class="btn-danger" :disabled="status.recoveryPending" @click="emit('delete')">
          {{ t('events.finishDeletion') }}
        </button>
      </div>
      <div v-else-if="loadError" class="empty">
        <p role="alert">{{ loadError }}</p>
        <button class="btn-secondary" @click="load">{{ t('common.retry') }}</button>
      </div>
      <p v-else-if="!tracks" class="empty" role="status">{{ t('common.loading') }}</p>
      <div v-else-if="!rows.length" class="empty">
        <h2>{{ t('events.emptyTitle') }}</h2>
        <p>{{ t('events.emptyBody') }}</p>
      </div>
      <div v-else class="table" :class="{ 'long-set': size >= 1000 }">
        <div
          class="table-body"
          role="grid"
          :aria-label="t('events.tracksOf', { name: event.name })"
          :aria-rowcount="visible.length + 1"
          :aria-multiselectable="picked ? true : undefined"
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
              :aria-selected="picked ? picked.has(row.id) : row.id === activeId"
              :data-index="item.index"
              :data-id="row.id"
              :data-selected="row.id === activeId"
              :style="rowStyle(item)"
              @click="picked ? pick(row) : open(row, false)"
            >
              <span role="gridcell" class="n dim">
                <!-- the row is what one presses, with the mouse or the keyboard -->
                <input
                  v-if="picked"
                  type="checkbox"
                  class="tick"
                  tabindex="-1"
                  aria-hidden="true"
                  :checked="picked.has(row.id)"
                  :disabled="!removable(row)"
                />
                <template v-else>{{ row.n }}</template>
              </span>
              <span role="gridcell" class="track">
                <TrackSleeve :title="row.track.title" :artist="row.track.artist" :cover="row.track.cover_url" />
                <span class="names">
                  <span class="title-line">
                    <span class="cut name" :title="shownAs(row.track).title ?? ''">
                      {{ shownAs(row.track).title || t('track.untitled') }}
                    </span>
                    <SpotifyAttributionLink
                      v-if="row.track.spotify_track_id"
                      kind="track"
                      :spotify-id="row.track.spotify_track_id"
                      :tabindex="item.index === reach ? 0 : -1"
                    />
                  </span>
                  <span class="artist-under cut dim">{{ shownAs(row.track).artist }}</span>
                </span>
              </span>
              <span role="gridcell" class="artist cut dim" :title="shownAs(row.track).artist ?? ''">
                {{ shownAs(row.track).artist }}
              </span>
              <span role="gridcell" class="end dim">
                {{ formatDuration(shownAs(row.track).duration_ms) }}
              </span>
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
            <template v-if="!size && filter === 'all' && !query">
              <h2>{{ t('events.outsideSet') }}</h2>
              <button class="btn-secondary" @click="filter = left.length ? 'left' : 'ignored'">
                {{ t(left.length ? 'work.count.left' : 'work.count.ignored', left.length || numberOf('ignored')) }}
              </button>
            </template>
            <template v-else>
              <h2>{{ t('events.noMatch') }}</h2>
              <button class="btn-secondary" @click="showAll">{{ t('events.clearFilters') }}</button>
            </template>
          </div>
        </div>
      </div>

      <NoticeBar class="outcome" :notice="notice" @close="notice = null" />
      <footer v-if="picked" class="next">
        <span class="cut" role="status">
          {{ t('events.picked', pickedRows.length) }}
          <span v-if="hiddenOf(pickedRows)" class="cue">{{ t('events.pickedHidden', hiddenOf(pickedRows)) }}</span>
        </span>
        <button
          v-if="pickable.length"
          class="btn-quiet"
          @click="pickShown"
        >
          {{ t('events.pickShown', pickable.length) }}
        </button>
        <span class="spacer" />
        <button class="btn-secondary" @click="stopPicking">{{ t('common.cancel') }}</button>
        <button
          class="btn-primary"
          :disabled="!pickedRows.length || status.recoveryPending"
          @click="removing = pickedRows.map((row) => row.id)"
        >
          {{ t('events.reviewRemoval') }}
        </button>
      </footer>
      <footer v-else-if="size && !unfinished && !inPanel && !loadError && !status.recoveryPending" class="next">
        <span class="dim cut" role="status">
          {{ filter !== 'all' || query ? t('events.visible', visible.length) : t('events.tracks', size) }}
        </span>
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
        <span v-else-if="loaded && numberOf('applied') === size" class="done play">
          <Icon name="ready" />{{ t('events.everythingApplied') }}
        </span>
      </footer>
    </div>

    <SidePanel v-if="panel === 'events'" :title="t('events.mine')" @close="closePanel">
      <EventList :events="events" :selected-id="event.id" @select="chooseEvent" />
    </SidePanel>
    <SidePanel v-else-if="panel === 'files'" :title="t('events.unlistedTitle')" @close="closePanel">
      <p class="dim">{{ t('events.unlistedBody') }}</p>
      <ul class="files">
        <li v-for="{ path } in unlisted" :key="path">{{ fileName(path) }}</li>
      </ul>
      <template #foot>
        <button class="btn-secondary" @click="openFolder">{{ t('events.openFolder') }}</button>
        <button class="btn-danger" :disabled="status.recoveryPending" @click="trashUnlisted">
          {{ t('events.trashUnlisted', unlisted.length) }}
        </button>
      </template>
    </SidePanel>
    <QueuePanel
      v-else-if="panel === 'queue'"
      :event-id="event.id"
      :rows="queued"
      :back="returning"
      @close="closePanel"
      @open="open"
      @retry="download"
      @select="chooseEvent"
    />
    <VersionPanel
      v-else-if="panel === 'version' && active"
      :key="`version-${active.id}`"
      :event="event"
      :row="active"
      :ticked="ticked.get(active.id)"
      @tick="tick(active.id, $event)"
      @close="closePanel"
      :on-linked="onChosen"
      @remove="remove(active)"
    />
    <TrackPanel
      v-else-if="panel === 'track' && active"
      :key="active.id"
      :row="active"
      :lead="leadFor(active.track)"
      :download="stateOf(active.track)"
      :note="note(active)"
      :ready="numberOf('busy') || loadError || status.recoveryPending ? 0 : counts.ready"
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
      :rows="rows"
      :hidden="hiddenReady"
      :reload="() => refresh().then(() => !loadError)"
      @close="applying = false"
      @applied="onApplied"
    />
    <RemoveTracksModal
      v-if="removing"
      :event="event"
      :track-ids="removing"
      @close="removing = null"
      @removed="onRemoved"
      @interrupted="onInterrupted"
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
.detail-head p {
  line-height: 18px;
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
  margin-left: -6px;
  padding: 0 6px;
  gap: 4px;
}
.figures:disabled {
  opacity: 1;
}
.progress {
  width: 68px;
  margin-right: 5px;
  border-radius: 2px;
  overflow: hidden;
  background: var(--line-strong);
}
.progress span {
  display: block;
  height: 4px;
  background: var(--play);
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
  min-width: 0;
}
.search input {
  min-height: 34px;
}

/* the state is a word: it keeps its place, the names share the rest */
.table-head,
.row {
  grid-template-columns: var(--index-width, 26px) minmax(0, 1.9fr) minmax(0, 1fr) 58px 151px;
  column-gap: 12px;
}
.table-body {
  position: relative;
  scroll-padding-top: 28px;
}
.long-set {
  --index-width: 42px;
}
.row {
  cursor: pointer;
}
.row > [role='gridcell'] {
  min-width: 0;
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
.names {
  flex: 1;
  min-width: 0;
}
.name {
  font-weight: 600;
}
.artist-under {
  display: none;
}
.files {
  margin: 0;
  padding: 0;
  list-style: none;
}
.files li {
  padding: 8px 0;
  border-bottom: 1px solid var(--line);
}
.row-note {
  grid-column: 2 / -1;
  padding-left: 40px; /* under the title, clear of the sleeve */
  white-space: pre-line;
}
.tick {
  display: block;
  margin: 0;
  pointer-events: none;
}
.none {
  margin-top: 48px;
}
@container (max-width: 670px) {
  .table-head,
  .row {
    grid-template-columns: var(--index-width, 23px) minmax(0, 1fr) 44px 136px;
  }
  .artist {
    display: none;
  }
  .artist-under {
    display: block;
    margin-top: -1px;
    font-size: var(--size-small);
    line-height: 15px;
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

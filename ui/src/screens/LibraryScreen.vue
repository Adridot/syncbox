<script setup lang="ts">
// The Spotify playlists kept in step with Rekordbox: each one gives its tag to
// its tracks. What matters is not that a track was recognised but that its
// Rekordbox entry carries the tag. The clear additions are sent together; a tag
// that looks wrong waits for the user.
import { computed, nextTick, ref, shallowRef, watch } from 'vue'
import { useI18n } from 'vue-i18n'

import { api, ApiError } from '../api/client'
import type { LibraryTrack, MyTag, PlaylistSyncResult, Source } from '../api/types'
import ChooseVersionModal from '../components/ChooseVersionModal.vue'
import EditTagsModal from '../components/EditTagsModal.vue'
import EmptyArtwork from '../components/EmptyArtwork.vue'
import FollowPlaylistModal from '../components/FollowPlaylistModal.vue'
import Icon from '../components/Icon.vue'
import LibraryReviewPanel from '../components/LibraryReviewPanel.vue'
import LibraryTrackPanel from '../components/LibraryTrackPanel.vue'
import MenuButton from '../components/MenuButton.vue'
import ModalShell from '../components/ModalShell.vue'
import NoticeBar, { type Notice } from '../components/NoticeBar.vue'
import PlaylistSleeve from '../components/PlaylistSleeve.vue'
import SpotifyAttributionLink from '../components/SpotifyAttributionLink.vue'
import TagPicker from '../components/TagPicker.vue'
import TrackStatus from '../components/TrackStatus.vue'
import TrackTitle from '../components/TrackTitle.vue'
import WorkMeter from '../components/WorkMeter.vue'
import { vArrowKeys } from '../lib/arrowKeys'
import { acquisitionDetails, acquisitionError } from '../lib/acquisition'
import { formatShort, fromUtc } from '../lib/dates'
import { describeError, explain } from '../lib/errors'
import {
  NEXT_ICONS,
  WORKS,
  type WorkFilter,
  inSet,
  nextAction,
  nextLabel,
  stepTo,
  tallyOf,
  visibleRows,
} from '../lib/eventWork'
import { groupOf, libraryStatus } from '../lib/groups'
import { useLeads } from '../lib/leads'
import {
  type Doubt,
  type LibraryRow,
  arranged,
  doubtKey,
  doubtText,
  doubtsOf,
  isPending,
  libraryWorkOf,
  pickable,
  tagsToAdd,
  unprovenOf,
} from '../lib/libraryWork'
import { useRefreshOnReturn } from '../lib/refresh'
import { namesake } from '../lib/tags'
import { useTrackList } from '../lib/trackList'
import { formatDuration, trackName } from '../lib/tracks'
import { downloadItem, downloadKey, useDownloadsStore } from '../stores/downloads'
import { usePlaceStore } from '../stores/place'
import { useStatusStore } from '../stores/status'

const { t } = useI18n()
const status = useStatusStore()
const downloads = useDownloadsStore()
const place = usePlaceStore()
const { loadLeads, leadFor } = useLeads('library')

const sources = ref<Source[] | null>(null)
// only ever replaced as a whole: thousands of them, with nothing to follow inside
const tracks = shallowRef<LibraryTrack[]>([])
const catalog = ref<MyTag[]>([])
/** null = every playlist */
const openId = ref<number | null>(null)
const loadError = ref('')
const notice = ref<Notice | null>(null)
const syncing = ref(false)
const dialog = ref<'follow' | 'unfollow' | null>(null)
const choosing = ref<LibraryTrack | null>(null)
const tagging = ref<LibraryTrack[] | null>(null)

const say = (text: string) => (notice.value = { tone: 'success', text })
const complain = (cause: unknown) => (notice.value = { tone: 'error', text: describeError(cause) })

async function load() {
  try {
    const [list, all] = await Promise.all([
      api.get<{ sources: Source[] }>('/api/sources'),
      api.get<{ tracks: LibraryTrack[] }>('/api/library/tracks'),
    ])
    const first = !sources.value
    sources.value = list.sources.sort((a, b) => a.name.localeCompare(b.name))
    tracks.value = all.tracks
    if (openId.value !== null && !open.value) turnTo(null)
    if (first) arrange()
    if (all.tracks.some((track) => groupOf(track.status) === 'find')) await loadLeads()
    loadError.value = ''
  } catch (cause) {
    loadError.value = describeError(cause)
  }
}
/** A failed action always says why; the list follows either way. */
async function act(request: () => Promise<unknown>) {
  notice.value = null
  await request().catch(complain)
  await load()
}

// --- reading the playlists ---------------------------------------------------
const DAY_MS = 24 * 3600 * 1000
const lastRead = (source: Source) =>
  source.last_synced_at ? fromUtc(source.last_synced_at).getTime() : 0
/** the last time they were all read without being asked: one that Spotify
    refuses would have them read again at each return */
let tried = 0
useRefreshOnReturn(async () => {
  void api
    .get<{ tags: MyTag[] }>('/api/mytags')
    .then(({ tags }) => (catalog.value = tags))
    .catch(() => {}) // no tag to offer, the list still works
  await loadAndRead()
})
/** Read by itself once a day: a button nobody presses keeps nothing in step.
    Not while a drive is away: it waits for its return. */
async function loadAndRead() {
  await load()
  const oldest = Math.min(...(sources.value ?? []).filter((one) => one.enabled).map(lastRead))
  if (status.spotifyConnected && !status.unavailablePaths.length
    && sources.value?.length && Date.now() - Math.max(oldest, tried) > DAY_MS) {
    await sync(undefined, false)
  }
}
watch(
  () => downloads.finished,
  () => void load(),
)
// Rekordbox quits, or the drive is back: what could not be compared can be
watch(
  () => status.rbOpen || status.unavailablePaths.length > 0,
  (blocked) => blocked || void loadAndRead(),
)
// the engine forgot the playlists: so does what is on screen, before anything
// is worked out from it again
watch(
  () => place.spotifyLeft,
  () => {
    sources.value = null
    tracks.value = []
  },
  { flush: 'sync' },
)

/** The playlists the last reading could not reach, until they are read. Each
    one can be read alone: the others have nothing to do again. */
const unread = ref(new Map<number, { tried: boolean; why: string }>())
/** all of them were asked: how many answered means something */
const counted = ref(false)
const unreadSources = computed(() => (sources.value ?? []).filter((source) => unread.value.has(source.id)))
const unreadText = computed(() => {
  const named = (tried: boolean) =>
    unreadSources.value.filter((source) => unread.value.get(source.id)!.tried === tried)
      .map((source) => source.name || `#${source.id}`)
  const [failed, skipped] = [named(true), named(false)]
  const total = sources.value?.length ?? 0
  return [
    counted.value && t('library.syncCount', { synced: total - unreadSources.value.length, total }, total),
    failed.length && t('library.unreadable', { names: failed.join(', ') }, failed.length),
    skipped.length && t('library.skipped', { names: skipped.join(', ') }),
    ...new Set(unreadSources.value.map((source) => unread.value.get(source.id)!.why)),
  ].filter(Boolean).join(' ')
})

/** One reading at a time; that of a playlist just followed waits its turn. */
let reading = Promise.resolve()
function sync(only?: Source[], asked = true) {
  if (only || !syncing.value) reading = reading.then(() => read(only, asked))
  return reading
}
const retryUnread = () =>
  sync(unreadSources.value.length === sources.value?.length ? undefined : unreadSources.value)
function note({ results = [] }: Partial<PlaylistSyncResult>) {
  counted.value = true
  unread.value = new Map(
    results
      .filter((row) => ['failed', 'not_attempted'].includes(row.outcome) || row.error)
      .map((row) => [row.source_id, {
        tried: row.outcome !== 'not_attempted',
        why: row.error_code === 'QUOTA_EXCEEDED' ? t('library.quota') : (explain(row.error ?? '') ?? ''),
      }]),
  )
}
/** Asking for the next one is pointless when the network, the session or the
    quota is what failed: the engine stops there too when it reads them all. */
async function readEach(only: Source[]) {
  for (const source of only) {
    try {
      await api.post(`/api/sources/${source.id}/sync`)
      unread.value.delete(source.id)
    } catch (cause) {
      if (!(cause instanceof ApiError)) throw cause
      const { code, body } = cause
      const quota = body.error_code === 'QUOTA_EXCEEDED'
      if (!unread.value.has(source.id)) counted.value = false
      unread.value.set(source.id, { tried: true, why: quota ? t('library.quota') : describeError(cause) })
      if (code !== 'conflict' && (code !== 'spotify_api_error' || quota || body.status_code === 401)) return
    }
  }
}

async function read(only?: Source[], asked = true) {
  syncing.value = true
  notice.value = null
  const known = tracks.value.length
  try {
    if (only) await readEach(only)
    else {
      note(await api.post<PlaylistSyncResult>('/api/sources/sync'))
      tried = Date.now()
    }
    await load()
    // asked for: the user expects the list to change
    if (asked) arrange()
    const added = tracks.value.length - known
    if (added > 0) say(t('library.newTracks', added))
  } catch (cause) {
    // the daily reading is nobody's request: offline, it waits for the next time
    if (!asked) return
    if (cause instanceof ApiError && cause.body.results) note(cause.body)
    else complain(cause)
  } finally {
    syncing.value = false
  }
}

// --- the rows, and what each of them waits for -------------------------------
const open = computed(() => sources.value?.find((source) => source.id === openId.value))
const nameOf = (id: number) => sources.value?.find((source) => source.id === id)?.name || `#${id}`
const stateOf = (track: LibraryTrack) => downloads.states[downloadKey('library', track.id)]
const bySource = computed(() => {
  const by = new Map<number, LibraryTrack[]>()
  for (const track of tracks.value) {
    const own = by.get(track.source_id)
    if (own) own.push(track)
    else by.set(track.source_id, [track])
  }
  return (sources.value ?? []).map((source) => ({ source, own: by.get(source.id) ?? [] }))
})
const doubts = computed(() =>
  bySource.value.flatMap(({ source, own }) => doubtsOf(source, own, place.confirmed, place.doubted)))
watch(doubts, (now) => {
  for (const { source, tag, instead } of now) place.doubtTag(doubtKey(source, tag), instead)
})
const unproven = computed(
  () => new Set(bySource.value.flatMap(({ source, own }) => unprovenOf(source, own, place.confirmed))),
)
const suspects = computed(() => new Set(doubts.value.flatMap((doubt) => doubt.ids)))
/** sent when the engine stopped: neither ready nor applied until it is checked */
const NONE = new Set<number>() // the same one: nothing to work out again
const uncertain = computed(() => {
  if (!status.recoveryPending || status.recovery?.kind !== 'library') return NONE
  return new Set(status.recovery.track_ids)
})
const rows = computed<LibraryRow[]>(() =>
  tracks.value.map((track) => {
    const lead = groupOf(track.status) === 'find' ? leadFor(track) : undefined
    const work = uncertain.value.has(track.id) ? 'unknown'
      : suspects.value.has(track.id) ? 'suspect'
      : unproven.value.has(track.id) ? 'unchecked'
      : libraryWorkOf(track, lead, lead && stateOf(track))
    return { id: track.id, track, work, n: null }
  }),
)
/** Where each track is in the list. Worked out when the user opens a playlist
    or a filter, settles a tag or asks for a reading, never when a download or a
    write ends: no row moves by itself. */
const order = ref(new Map<number, number>())
const arrange = () => (order.value = arranged(rows.value))
const scoped = computed(() => {
  const last = order.value.size
  const at = (row: LibraryRow) => order.value.get(row.id) ?? last
  return rows.value
    .filter((row) => openId.value === null || row.track.source_id === openId.value)
    .sort((a, b) => at(a) - at(b))
})
const tally = computed(() => tallyOf(scoped.value))
const size = computed(() => scoped.value.filter(inSet).length)
const summary = computed(() => {
  const at = open.value && lastRead(open.value)
  return [t('events.tracks', size.value), at && t('library.lastRead', { day: formatShort(new Date(at)) })]
    .filter(Boolean).join(', ')
})

/** What is left to do in each playlist, what needs most care first; nothing
    for those that are up to date. */
const works = computed(() => {
  const by = new Map<number | null, LibraryRow[]>([[null, []]])
  for (const row of rows.value) {
    if (!isPending(row.work)) continue
    by.get(null)!.push(row)
    const own = by.get(row.track.source_id)
    if (own) own.push(row)
    else by.set(row.track.source_id, [row])
  }
  return new Map([...by].map(([id, list]) => {
    const tally = tallyOf(list)
    return [id, WORKS.filter((work) => tally[work]).map((work) => t(`work.count.${work}`, tally[work]!)).join(', ')]
  }))
})
const everything = ref(false)
const shownSources = computed(() =>
  (sources.value ?? []).filter(
    (source) =>
      everything.value || works.value.get(source.id) || unread.value.has(source.id) ||
      source.id === openId.value || !source.last_synced_at,
  ),
)
const quiet = computed(() => (sources.value?.length ?? 0) - shownSources.value.length)

const filter = ref<WorkFilter>('all')
const query = ref('')
const visible = computed(() => visibleRows(scoped.value, filter.value, query.value))
function showAll() {
  filter.value = 'all'
  query.value = ''
}
// the last track of a group was dealt with: back to the whole list, as it was
let emptied = false
watch(tally, (now) => {
  if (filter.value === 'all' || filter.value === 'changes' || now[filter.value]) return
  emptied = true
  filter.value = 'all'
})
// The request stays searchable under its own name. Call out the local
// recording only when the two would read differently in the list.
function versionOf(track: LibraryTrack) {
  const local = track.matched_version
  if (!local) return ''
  const duration = formatDuration(local.duration_ms)
  if (local.title === track.title && local.artist === track.artist && duration === formatDuration(track.duration_ms)) return ''
  return [trackName(local) || t('track.untitled'), duration].filter(Boolean).join(' · ')
}
function explained({ track, work }: LibraryRow): string {
  if (groupOf(track.status) !== 'find') return acquisitionDetails(stateOf(track))
  return work === 'busy' ? '' : acquisitionError(stateOf(track)?.error)
}

// --- where the user is -------------------------------------------------------
const {
  stage, body, activeId, reach, list,
  focusRow, focusPanel, enterPanel, keepFocus, onSearchKey, isHidden, hiddenOf,
} = useTrackList(() => visible.value, query)
const { rowItems, totalSize, measure, rowStyle } = list
const active = computed(() => rows.value.find((row) => row.id === activeId.value))

const panel = ref<'track' | 'review' | null>(null)
/** tags are on their way to Rekordbox: what they are about stays on screen */
const writing = ref(false)
/** the tracks under review, by their numbers */
const reviewing = ref<number[]>([])

/** `keyboard`: Return opens it and goes in; a click leaves the keyboard on the
    list. */
function openRow(row: LibraryRow, keyboard = true) {
  if (writing.value) return
  if (!visible.value.includes(row)) showAll()
  activeId.value = row.id
  panel.value = 'track'
  if (keyboard) void enterPanel(row.id)
}
function closePanel() {
  const inside = document.activeElement?.closest('.side-panel')
  panel.value = null
  // the review cannot do it once it is gone, and what it wrote is settled
  writing.value = false
  // Disabling the submit button during a write can move focus to the body.
  if (inside || (document.activeElement === document.body && stage.value?.isConnected)) void focusRow()
}
watch(active, (row) => !row && panel.value === 'track' && closePanel())
/** Nothing of a playlist follows to the next one: neither ticks, nor a filter,
    nor what was about to be written. */
function turnTo(id: number | null) {
  if (writing.value || id === openId.value) return
  openId.value = id
  panel.value = null
  activeId.value = null
  picked.value.clear()
  showAll()
  arrange()
  void nextTick(() => list.goTo(visible.value[0]?.id ?? 0))
}
watch([filter, query], async (_now, [before]) => {
  if (filter.value !== before && !emptied) arrange()
  emptied = false
  await nextTick()
  const el = body.value?.closest('.table-body')
  if (el && (activeId.value === null || !list.goTo(activeId.value))) el.scrollTop = 0
})

function onListKey(event: KeyboardEvent) {
  const to = stepTo(event, reach.value, visible.value.length - 1)
  const row = visible.value[reach.value]
  if (to !== undefined) {
    event.preventDefault()
    if (panel.value === 'track') panel.value = null
    activeId.value = visible.value[to].id
    void focusRow()
  } else if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'a') {
    event.preventDefault()
    pickShown()
  } else if (event.metaKey || event.ctrlKey || event.altKey) {
    return // not ours
  } else if (event.key === 'Escape') {
    if (panel.value) writing.value || closePanel()
    else if (picked.value.size) picked.value.clear()
    else if (query.value || filter.value !== 'all') {
      showAll()
      void focusRow()
    }
  } else if (row && !(event.target as Element).closest('button, input, a')) {
    if (event.key === ' ') pick(row)
    else if (event.key === 'Enter') openRow(row)
    else return
    event.preventDefault()
  }
}
// --- several at once ---------------------------------------------------------
/** the numbers ticked, kept whatever the filter and the search show */
const picked = ref(new Set<number>())
const pickedRows = computed(() => scoped.value.filter((row) => picked.value.has(row.id) && pickable(row)))
const pickedReady = computed(() => pickedRows.value.filter((row) => row.work === 'ready'))
const shownPickable = computed(() => visible.value.filter(pickable))
const allPicked = computed(
  () => shownPickable.value.length > 0 && shownPickable.value.every((row) => picked.value.has(row.id)),
)
const somePicked = computed(() => !allPicked.value && shownPickable.value.some((row) => picked.value.has(row.id)))
function pick(row: LibraryRow) {
  activeId.value = row.id
  if (pickable(row) && !picked.value.delete(row.id)) picked.value.add(row.id)
}
function pickShown() {
  const every = allPicked.value
  for (const { id } of shownPickable.value) every ? picked.value.delete(id) : picked.value.add(id)
}
// --- the next thing to do ----------------------------------------------------
const ready = computed(() => scoped.value.filter((row) => row.work === 'ready'))
/** what else can be settled here, while the clear additions wait */
const next = computed(() => nextAction(scoped.value.filter((row) => row.work !== 'ready')))
const nextShown = computed(() =>
  next.value && (!ready.value.length || ['get', 'failed'].includes(next.value.kind)) ? next.value : null,
)
/** What is written is a tag: it is what the button names, when there is one. */
function reviewLabel(batch: LibraryRow[]) {
  const tags = new Set(batch.flatMap((row) => tagsToAdd(row.track)))
  const from = new Set(batch.map((row) => row.track.source_id))
  const n = batch.length
  return tags.size === 1 ? t('library.reviewTag', { n, tag: [...tags][0] }, n)
    : from.size === 1 ? t('library.reviewFrom', { n, name: nameOf([...from][0]) }, n)
    : t('library.review', n)
}
function review(batch: LibraryRow[]) {
  notice.value = null
  reviewing.value = batch.map((row) => row.id)
  panel.value = 'review'
  void focusPanel()
}
function doNext() {
  if (!next.value) return
  if (next.value.kind === 'get' || next.value.kind === 'failed') void download(next.value.rows)
  else openRow(next.value.rows[0])
}
async function download(batch: LibraryRow[]) {
  notice.value = null
  const { ok, failed, refused } = await downloads.run(batch.map((row) => downloadItem(leadFor(row.track))))
  if (failed) notice.value = { tone: 'error', text: refused ?? t('find.failed', { ok, failed }) }
  else if (ok) say(t('find.downloaded', ok))
}
function onWritten() {
  picked.value.clear()
  void load()
}

// --- the playlists and their tags --------------------------------------------
const patch = (source: Source, values: Partial<Source>) =>
  act(() => api.patch(`/api/sources/${source.id}`, values))
const doubtOf = (row: LibraryRow) => doubts.value.find((doubt) => doubt.ids.includes(row.id))
const openDoubts = computed(() => doubts.value.filter((doubt) => doubt.source.id === openId.value))
async function useInstead({ source, tag, instead }: Doubt) {
  await patch(source, { tags: source.tags.map((one) => (one === tag ? instead : one)) })
  arrange()
  if (notice.value?.tone !== 'error') say(t('library.tagUsed', { tag: instead }))
}
function keepTag({ source, tag, ids }: Doubt) {
  place.confirmTag(doubtKey(source, tag))
  arrange()
  say(t('library.tagKept', { n: ids.length, tag }, ids.length))
}
const decide = (batch: LibraryRow[], verb: 'ignore' | 'restore') =>
  act(async () => {
    for (const { id } of batch) await api.post(`/api/library/tracks/${id}/${verb}`)
  })
async function ignorePicked() {
  const batch = pickedRows.value
  picked.value.clear()
  await decide(batch, 'ignore')
}
async function unfollow() {
  dialog.value = null
  const gone = open.value!
  await act(() => api.delete(`/api/sources/${gone.id}`))
  if (!sources.value?.some((source) => source.id === gone.id)) place.forgetTags(doubtKey(gone, ''))
}
async function onFollowed(source: Source) {
  dialog.value = null
  await load()
  turnTo(source.id)
  await sync([source])
}
function onTagged() {
  tagging.value = null
  picked.value.clear()
  void load()
}
</script>

<template>
  <div class="split">
    <aside class="split-list" :aria-label="t('nav.library')">
      <div class="split-head">
        <button class="btn-secondary" :disabled="writing" @click="dialog = 'follow'">
          <Icon name="plus" />{{ t('library.follow') }}
        </button>
        <span class="spacer" />
        <button
          v-if="sources?.length"
          class="btn-icon"
          :disabled="syncing || writing"
          :aria-label="t('library.readAll')"
          :title="t('library.readAll')"
          @click="sync()"
        >
          <Icon name="refresh" />
        </button>
      </div>
      <ul v-if="sources?.length" v-arrow-keys class="split-items">
        <li v-for="source in [null, ...shownSources]" :key="source?.id ?? 0">
          <button
            class="split-item"
            :aria-current="(source?.id ?? null) === openId"
            :disabled="writing && (source?.id ?? null) !== openId"
            @click="turnTo(source?.id ?? null)"
          >
            <PlaylistSleeve :source="source" :sources="sources" />
            <span class="playlist">
              <span class="name cut" :title="source?.name">{{ source ? source.name : t('library.all') }}</span>
              <span v-if="source && unread.has(source.id)" class="state stop cut">{{ t('library.unread') }}</span>
              <span
                v-else
                class="state"
                :class="{ cue: works.get(source?.id ?? null) }"
                :title="works.get(source?.id ?? null)"
              >
                {{ works.get(source?.id ?? null) || t(source && !source.last_synced_at ? 'library.unread' : 'library.upToDate') }}
              </span>
            </span>
          </button>
        </li>
      </ul>
      <div v-if="quiet || everything" class="split-foot">
        <span class="dim cut">{{
          everything ? t('library.sources', sources?.length ?? 0) : t('library.quiet', quiet)
        }}</span>
        <button class="btn-quiet" @click="everything = !everything">
          {{ t(everything ? 'library.showLess' : 'performances.showAll') }}
        </button>
      </div>
    </aside>

    <div ref="stage" class="library">
      <section class="split-detail stage" :aria-label="open?.name ?? t('library.all')">
        <div v-if="loadError" class="empty">
          <p role="alert">{{ loadError }}</p>
          <button class="btn-secondary" @click="load">{{ t('common.retry') }}</button>
        </div>
        <p v-else-if="!sources" class="empty" role="status">{{ t('common.loading') }}</p>
        <div v-else-if="!sources.length" class="empty">
          <EmptyArtwork place="library" />
          <h2>{{ t('library.noneTitle') }}</h2>
          <p>{{ t('library.noneBody') }}</p>
          <button class="btn-primary" @click="dialog = 'follow'">{{ t('library.follow') }}</button>
        </div>
        <template v-else>
          <header class="detail-head">
            <div class="playlist-head">
              <PlaylistSleeve :source="open" :sources="sources" />
              <div class="playlist">
                <h1 class="cut" :title="open?.name">{{ open?.name ?? t('library.all') }}</h1>
                <p class="dim cut">{{ summary }}</p>
              </div>
            </div>
            <template v-if="open">
              <SpotifyAttributionLink kind="playlist" :spotify-id="open.spotify_playlist_id" />
              <MenuButton :label="t('common.more')">
                <button role="menuitem" :disabled="syncing || writing" @click="sync([open])">
                  {{ t('events.refresh') }}
                </button>
                <hr />
                <button class="danger" role="menuitem" :disabled="writing" @click="dialog = 'unfollow'">
                  {{ t('library.unfollow') }}
                </button>
              </MenuButton>
            </template>
          </header>

          <div v-if="unreadSources.length" class="hint unread" role="alert">
            <Icon name="alert" />
            <span class="why">{{ unreadText }}</span>
            <button class="btn-secondary" :disabled="syncing || writing" @click="keepFocus(retryUnread)">
              {{ t('library.retry', { n: unreadSources.length, name: unreadSources[0].name }, unreadSources.length) }}
            </button>
          </div>
          <div v-if="open" class="hint">
            {{ t('tags.ofPlaylist') }}
            <TagPicker
              :model-value="open.tags"
              :catalog="catalog"
              :label="t('tags.add')"
              :suggestion="namesake(open.name, catalog)"
              :inert="writing"
              @update:model-value="(tags) => patch(open!, { tags })"
            />
          </div>
          <div v-for="doubt in openDoubts" :key="doubt.tag" class="hint doubt">
            <span>{{ doubtText(doubt) }}</span>
            <span class="answers">
              <button class="btn-secondary" :disabled="writing" @click="keepFocus(() => useInstead(doubt))">
                {{ t('library.useTag', { tag: doubt.instead }) }}
              </button>
              <button class="btn-secondary" :disabled="writing" @click="keepFocus(() => keepTag(doubt))">
                {{ t('library.keepTag', { tag: doubt.tag }) }}
              </button>
            </span>
          </div>

          <div v-if="scoped.length" class="tools">
            <WorkMeter v-model="filter" :tally="tally" :size="size" />
            <span class="icon-field search">
              <Icon name="search" />
              <input
                ref="search"
                v-model="query"
                type="search"
                autocomplete="off"
                :spellcheck="false"
                :placeholder="t('events.search')"
                :aria-label="t('library.searchLabel')"
                aria-keyshortcuts="Meta+F"
                @keydown="onSearchKey"
              />
            </span>
          </div>

          <div v-if="!scoped.length" class="empty">
            <EmptyArtwork place="library" />
            <h2>{{ t('events.noTracks') }}</h2>
            <button class="btn-secondary" :disabled="syncing || writing" @click="sync(open ? [open] : undefined)">
              <Icon name="refresh" />{{ t(open ? 'events.refresh' : 'library.readAll') }}
            </button>
          </div>
          <div v-else class="table">
            <div
              class="table-body"
              role="grid"
              :aria-label="t('events.tracksOf', { name: open?.name ?? t('library.all') })"
              :aria-rowcount="visible.length + 1"
              aria-multiselectable="true"
              @keydown="onListKey"
            >
              <div class="table-head" role="row" aria-rowindex="1">
                <span role="columnheader">
                  <input
                    type="checkbox"
                    tabindex="-1"
                    aria-keyshortcuts="Meta+A"
                    :checked="allPicked"
                    :indeterminate="somePicked"
                    :disabled="!shownPickable.length"
                    :aria-label="t('events.pickShown', shownPickable.length)"
                    :title="t('events.pickShown', shownPickable.length)"
                    @change="pickShown"
                  />
                </span>
                <span role="columnheader" class="title-heading">{{ t('events.column.title') }}</span>
                <span role="columnheader" class="artist">{{ t('events.column.artist') }}</span>
                <span role="columnheader">{{ t('library.tag') }}</span>
                <span role="columnheader" class="end duration">{{ t('trackPanel.duration') }}</span>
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
                  :aria-selected="picked.has(row.id)"
                  :data-index="item.index"
                  :data-id="row.id"
                  :data-selected="row.id === activeId"
                  :style="rowStyle(item)"
                  @click="openRow(row, false)"
                >
                  <!-- the whole cell ticks; from the keyboard Space does, and ⌘A for all -->
                  <span role="gridcell" class="tick" @click.stop="pick(row)">
                    <input
                      type="checkbox"
                      tabindex="-1"
                      aria-hidden="true"
                      :checked="picked.has(row.id)"
                      :disabled="!pickable(row)"
                    />
                  </span>
                  <TrackTitle
                    role="gridcell"
                    :track="row.track"
                    :unnamed="t('track.untitled')"
                    :link-tab="item.index === reach ? 0 : -1"
                  />
                  <span role="gridcell" class="artist cut dim" :title="row.track.artist ?? ''">
                    {{ row.track.artist }}
                  </span>
                  <span
                    v-if="row.work === 'ready' || row.work === 'suspect'"
                    role="gridcell"
                    class="cut"
                    :class="{ cue: row.work === 'suspect' }"
                    :title="tagsToAdd(row.track).join(', ')"
                  >
                    + {{ tagsToAdd(row.track).join(', ') }}
                  </span>
                  <span v-else role="gridcell" class="cut dim" :title="row.track.tags.join(', ')">
                    {{ row.track.tags.join(', ') }}
                  </span>
                  <span role="gridcell" class="end duration dim">{{ formatDuration(row.track.duration_ms) }}</span>
                  <span role="gridcell">
                    <TrackStatus
                      :work="row.work"
                      :status="libraryStatus(row.track)"
                      :download="stateOf(row.track)"
                      :provider="leadFor(row.track).acquisition?.provider"
                    />
                  </span>
                  <span v-if="versionOf(row.track)" role="gridcell" class="row-note linked">
                    <Icon name="versions" />
                    <span class="cut" :title="versionOf(row.track)">{{ t('version.associated') }} · {{ versionOf(row.track) }}</span>
                  </span>
                  <span v-if="explained(row)" role="gridcell" class="row-note">{{ explained(row) }}</span>
                </div>
              </div>
              <div v-if="!visible.length" class="empty none">
                <Icon name="search" />
                <h2>{{ t('events.noMatch') }}</h2>
                <button class="btn-secondary" @click="showAll">{{ t('events.clearFilters') }}</button>
              </div>
            </div>
          </div>

          <NoticeBar class="outcome" :notice="notice" @close="notice = null" />
          <footer v-if="panel !== 'review' && pickedRows.length" class="next">
            <span class="cut" role="status">
              {{ t('events.picked', pickedRows.length) }}
              <span v-if="hiddenOf(pickedRows)" class="cue">{{ t('events.pickedHidden', hiddenOf(pickedRows)) }}</span>
            </span>
            <span class="spacer" />
            <button class="btn-quiet" @click="keepFocus(() => picked.clear())">{{ t('common.cancel') }}</button>
            <MenuButton :label="t('library.pickedActions')">
              <button role="menuitem" @click="tagging = pickedRows.map((row) => row.track)">
                {{ t('tags.editPicked', pickedRows.length) }}
              </button>
              <button role="menuitem" @click="keepFocus(ignorePicked)">{{ t('library.ignorePicked', pickedRows.length) }}</button>
            </MenuButton>
            <button
              v-if="pickedReady.length"
              :class="panel ? 'btn-secondary' : 'btn-primary'"
              :disabled="status.recoveryPending"
              :title="reviewLabel(pickedReady)"
              @click="review(pickedReady)"
            >
              <Icon name="review" /><span class="cut">{{ reviewLabel(pickedReady) }}</span>
            </button>
          </footer>
          <footer v-else-if="panel !== 'review' && scoped.length" class="next">
            <span class="dim cut" role="status">
              {{ filter !== 'all' || query ? t('events.visible', visible.length) : t('events.tracks', size) }}
            </span>
            <span class="spacer" />
            <template v-if="!status.recoveryPending">
              <button
                v-if="nextShown"
                :class="panel || ready.length ? 'btn-secondary' : 'btn-primary'"
                :title="nextLabel(nextShown, leadFor)"
                @click="doNext"
              >
                <Icon :name="NEXT_ICONS[nextShown.kind]" /><span class="cut">{{ nextLabel(nextShown, leadFor) }}</span>
              </button>
              <span v-else-if="tally.busy" class="fetch" role="status">{{ t('next.busy', tally.busy) }}</span>
              <template v-if="ready.length">
                <span v-if="hiddenOf(ready)" class="cue">{{ t('next.hidden', hiddenOf(ready)) }}</span>
                <button
                  :class="panel ? 'btn-secondary' : 'btn-primary'"
                  :title="reviewLabel(ready)"
                  @click="review(ready)"
                >
                  <Icon name="review" /><span class="cut">{{ reviewLabel(ready) }}</span>
                </button>
              </template>
            </template>
          </footer>
        </template>
      </section>

      <LibraryReviewPanel
        v-if="panel === 'review'"
        v-model:writing="writing"
        :rows="rows"
        :ids="reviewing"
        :is-hidden="isHidden"
        :name-of="nameOf"
        :unread="unreadSources.map((source) => source.name)"
        :reload="() => load().then(() => !loadError)"
        @close="closePanel"
        @written="onWritten"
      />
      <LibraryTrackPanel
        v-else-if="panel === 'track' && active"
        :key="active.id"
        :row="active"
        :source="nameOf(active.track.source_id)"
        :lead="leadFor(active.track)"
        :download="stateOf(active.track)"
        :note="explained(active)"
        :doubt="doubtOf(active)"
        :opened="active.track.source_id === openId"
        @close="closePanel"
        @changed="load"
        @review="review([active])"
        @version="choosing = active.track"
        @tags="tagging = [active.track]"
        @playlist="turnTo(active.track.source_id)"
        @ignore="decide([active], 'ignore')"
        @restore="decide([active], 'restore')"
      />
    </div>

    <FollowPlaylistModal
      v-if="dialog === 'follow'"
      :followed="(sources ?? []).map((source) => source.spotify_playlist_id)"
      :catalog="catalog"
      @close="dialog = null"
      @added="onFollowed"
    />
    <ModalShell
      v-if="dialog === 'unfollow' && open"
      :title="t('library.unfollowTitle', { name: open.name })"
      @close="dialog = null"
    >
      <p>{{ t('library.unfollowBody') }}</p>
      <template #foot>
        <button class="btn-secondary" @click="dialog = null">{{ t('common.cancel') }}</button>
        <button class="btn-danger" @click="unfollow">{{ t('library.unfollowConfirm') }}</button>
      </template>
    </ModalShell>
    <ChooseVersionModal
      v-if="choosing"
      :track="choosing"
      :path="`/api/library/tracks/${choosing.id}`"
      @close="choosing = null"
      @chosen="((choosing = null), load())"
    />
    <EditTagsModal
      v-if="tagging"
      :tracks="tagging"
      :catalog="catalog"
      @close="tagging = null"
      @saved="onTagged"
    />
  </div>
</template>

<style scoped>
.library {
  display: flex;
  min-width: 0;
  min-height: 0;
}
.split-foot {
  justify-content: space-between;
}
.split-item, .playlist-head {
  display: flex;
  align-items: center;
  gap: 10px;
}
.split-item {
  padding: 8px;
  margin-bottom: 2px;
}
.split-item .name {
  font-weight: 600;
}
.split-item .state {
  margin-top: 2px;
  text-wrap: pretty;
}
.playlist-head {
  --art-size: 52px;
  gap: 12px;
}
.playlist {
  min-width: 0;
  flex: 1;
}
.split-item .state.stop {
  color: var(--stop);
}
.detail-head {
  padding-bottom: 12px;
}
.unread,
.doubt {
  flex-wrap: nowrap;
  margin: 0 20px 10px;
  padding: 7px 8px 7px 12px;
  border-left: 3px solid var(--cue);
  background: var(--bg-raised);
}
.unread {
  border-color: var(--stop);
}
.unread .icon {
  color: var(--stop);
}
.why,
.doubt > :first-child {
  flex: 1;
}
.answers {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 6px;
}
/* apart from the figures: one more of them does not push the list down */
.tools {
  display: flex;
  align-items: flex-start;
  padding-right: 20px;
}
.tools > .meter {
  flex: 1;
}
.search {
  flex: 0 1 210px;
  min-width: 120px;
}
@container (max-width: 670px) {
  .search {
    flex-basis: 140px;
  }
}
.table-head,
.row {
  grid-template-columns: 16px minmax(0, 1.9fr) minmax(0, 1fr) minmax(100px, 0.85fr) 52px 151px;
  column-gap: 12px;
}
.table-body {
  position: relative;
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
/* the edge of the row is part of it: easy to hit without opening the track */
.tick {
  display: flex;
  align-items: center;
  align-self: stretch;
  margin: 0 -6px 0 -20px;
  padding-left: 20px;
}
.tick input {
  pointer-events: none;
}
.row-note {
  grid-column: 2 / -1;
  padding-left: var(--track-indent);
  white-space: pre-line;
}
.linked {
  display: flex;
  align-items: center;
  gap: 5px;
  margin-top: 0;
}
@container (max-width: 800px) {
  .table-head,
  .row {
    grid-template-columns: 16px minmax(0, 1fr) minmax(100px, 0.4fr) 48px 136px;
  }
  .artist {
    display: none;
  }
  .row :deep(.artist-under) {
    display: block;
  }
}
@container (max-width: 580px) {
  .table-head,
  .row {
    grid-template-columns: 16px minmax(0, 1fr) 94px 128px;
    column-gap: 8px;
  }
  .duration {
    display: none;
  }
}
</style>

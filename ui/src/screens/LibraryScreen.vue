<script setup lang="ts">
// The Spotify playlists kept in step with Rekordbox: each one gives its tag to
// its tracks. What matters is not that a track was recognised but that its
// Rekordbox entry carries the tag, so that is what the lights show.
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'

import { api, ApiError } from '../api/client'
import type { LibraryTrack, MyTag, PlaylistSyncResult, Source } from '../api/types'
import ApplyLibraryModal from '../components/ApplyLibraryModal.vue'
import ChooseVersionModal from '../components/ChooseVersionModal.vue'
import DownloadAll from '../components/DownloadAll.vue'
import EditTagsModal from '../components/EditTagsModal.vue'
import FindActions from '../components/FindActions.vue'
import FollowPlaylistModal from '../components/FollowPlaylistModal.vue'
import GroupFilters from '../components/GroupFilters.vue'
import Icon from '../components/Icon.vue'
import MenuButton from '../components/MenuButton.vue'
import ModalShell from '../components/ModalShell.vue'
import NoticeBar, { type Notice } from '../components/NoticeBar.vue'
import SpotifyAttributionLink from '../components/SpotifyAttributionLink.vue'
import TagPicker from '../components/TagPicker.vue'
import TrackLight from '../components/TrackLight.vue'
import { acquisitionDetails, acquisitionError } from '../lib/acquisition'
import { formatShort, fromUtc } from '../lib/dates'
import { describeError } from '../lib/errors'
import {
  type GroupFilter,
  countStatuses,
  groupOf,
  libraryStatus,
  libraryTracks,
  sizeOf,
} from '../lib/groups'
import { useLeads } from '../lib/leads'
import { useRefreshOnReturn } from '../lib/refresh'
import { namesake } from '../lib/tags'
import { stateLabel } from '../lib/tracks'
import { useVirtualRows } from '../lib/virtualRows'
import { downloadKey, useDownloadsStore } from '../stores/downloads'
import { useStatusStore } from '../stores/status'

const { t } = useI18n()
const status = useStatusStore()
const downloads = useDownloadsStore()
const { loadLeads, leadFor } = useLeads('library')

const sources = ref<Source[] | null>(null)
const tracks = ref<LibraryTrack[]>([])
const catalog = ref<MyTag[]>([])
/** null = every playlist */
const openId = ref<number | null>(null)
const filter = ref<GroupFilter>('all')
/** tracks ticked to change several at once; null = not choosing */
const picked = ref<number[] | null>(null)
const loadError = ref('')
const notice = ref<Notice | null>(null)
const syncing = ref(false)
const dialog = ref<'follow' | 'apply' | 'unfollow' | null>(null)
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
    sources.value = list.sources.sort((a, b) => a.name.localeCompare(b.name))
    tracks.value = all.tracks
    if (!list.sources.some((source) => source.id === openId.value)) openId.value = null
    if (counts.value.all.find) await loadLeads()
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

const DAY_MS = 24 * 3600 * 1000
const lastRead = (source: Source) =>
  source.last_synced_at ? fromUtc(source.last_synced_at).getTime() : 0
useRefreshOnReturn(async () => {
  void api
    .get<{ tags: MyTag[] }>('/api/mytags')
    .then(({ tags }) => (catalog.value = tags))
    .catch(() => {}) // no tag to offer, the list still works
  await load()
  // read by itself once a day: a button nobody presses keeps nothing in step
  const newest = Math.max(0, ...(sources.value ?? []).map(lastRead))
  if (status.spotifyConnected && sources.value?.length && Date.now() - newest > DAY_MS)
    await sync(undefined, false)
})
watch(
  () => downloads.finished,
  () => void load(),
)

/** One reading at a time; that of a playlist just followed waits its turn. */
let reading = Promise.resolve()
function sync(source?: Source, asked = true) {
  if (source || !syncing.value) reading = reading.then(() => read(source, asked))
  return reading
}

function syncWarning({ results = [], summary }: Partial<PlaylistSyncResult>): Notice | null {
  const name = (result: PlaylistSyncResult['results'][number]) =>
    sources.value?.find((source) => source.id === result.source_id)?.name || `#${result.source_id}`
  const failed = results.filter((row) => row.outcome === 'failed' || (!row.outcome && row.error))
  const skipped = results.filter((row) => row.outcome === 'not_attempted')
  if ((!summary || summary.status === 'completed') && !failed.length && !skipped.length) return null
  const parts = [
    summary && t('library.syncCount', { synced: summary.synced, total: summary.total }, summary.total),
    failed.length && t('library.unreadable', { names: failed.map(name).join(', ') }, failed.length),
    skipped.length && t('library.skipped', { names: skipped.map(name).join(', ') }),
    failed.some((row) => row.error_code === 'QUOTA_EXCEEDED') && t('library.quota'),
    failed.some((row) => row.error === 'provider_unreachable') && t('errors.provider_unreachable'),
  ]
  return { tone: 'error', text: parts.filter(Boolean).join(' ') }
}

async function read(source?: Source, asked = true) {
  syncing.value = true
  notice.value = null
  const known = tracks.value.length
  try {
    if (source) await api.post(`/api/sources/${source.id}/sync`)
    else notice.value = syncWarning(await api.post<PlaylistSyncResult>('/api/sources/sync'))
    await load()
    const added = tracks.value.length - known
    if (added > 0 && !notice.value) say(t('library.newTracks', added))
  } catch (cause) {
    // the daily reading is nobody's request: offline, it waits for the next time
    if (asked) {
      const report = cause instanceof ApiError && syncWarning(cause.body)
      if (report) notice.value = report
      else complain(cause)
    }
  } finally {
    syncing.value = false
  }
}

const open = computed(() => sources.value?.find((source) => source.id === openId.value))
const scoped = computed(() =>
  open.value ? tracks.value.filter((track) => track.source_id === openId.value) : tracks.value,
)
const counts = computed(() => {
  const statuses: Record<string, string[]> = { all: [] }
  for (const track of tracks.value) {
    const status = libraryStatus(track)
    statuses.all.push(status)
    ;(statuses[track.source_id] ??= []).push(status)
  }
  return Object.fromEntries(
    Object.entries(statuses).map(([id, list]) => [id, countStatuses(list)]),
  )
})
const countsOf = (id: number | null) => counts.value[id ?? 'all'] ?? countStatuses([])
/** What is left to do in a playlist, empty when nothing is. */
function work(id: number | null): string {
  const { choose, find, unchecked, ready } = countsOf(id)
  return [
    find && t('events.toFind', find),
    choose && t('events.toChoose', choose),
    unchecked && t('library.unchecked', unchecked),
    ready && t('events.toApply', ready),
  ]
    .filter(Boolean)
    .join(', ')
}
const summary = computed(() => {
  const read = open.value && lastRead(open.value)
  return [
    t('events.tracks', sizeOf(countsOf(openId.value))),
    work(openId.value),
    read && t('library.lastRead', { day: formatShort(new Date(read)) }),
  ]
    .filter(Boolean)
    .join(', ')
})

const visible = computed(() => libraryTracks(scoped.value, filter.value))
const inScope = (group: string) =>
  scoped.value.filter((track) => groupOf(libraryStatus(track)) === group)
const ready = computed(() => inScope('ready'))
const missing = computed(() => inScope('find').map(leadFor))
const stateOf = (track: LibraryTrack) => downloads.states[downloadKey('library', track.id)]
const note = (track: LibraryTrack) =>
  groupOf(track.status) === 'find'
    ? acquisitionError(stateOf(track)?.error)
    : acquisitionDetails(stateOf(track))

const body = ref<HTMLElement | null>(null)
const { rowItems, totalSize, measure, rowStyle } = useVirtualRows(() => visible.value, body)
// ticks only ever cover what is on the list
watch([openId, filter], () => (picked.value &&= []))
const pickedTracks = computed(() =>
  tracks.value.filter((track) => picked.value?.includes(track.id)),
)

const patch = (values: Partial<Source>) =>
  act(() => api.patch(`/api/sources/${openId.value}`, values))
const track = (id: number, verb: 'ignore' | 'restore') =>
  act(() => api.post(`/api/library/tracks/${id}/${verb}`))
async function ignorePicked() {
  await act(async () => {
    for (const { id } of pickedTracks.value) await api.post(`/api/library/tracks/${id}/ignore`)
  })
  picked.value = null
}
async function unfollow() {
  dialog.value = null
  await act(() => api.delete(`/api/sources/${openId.value}`))
}
async function onFollowed(source: Source) {
  dialog.value = null
  await load()
  openId.value = source.id
  await sync(source)
}
function onApplied(imported: number, requested: number) {
  dialog.value = null
  if (imported === requested) say(t('library.applied', imported))
  else notice.value = {
    tone: 'error',
    text: t('library.appliedPartly', { imported, requested }, requested),
  }
  void load()
}
function onTagged() {
  tagging.value = picked.value = null
  void load()
}
</script>

<template>
  <div class="split">
    <aside class="split-list">
      <div class="split-head">
        <button class="btn-secondary" @click="dialog = 'follow'">
          <Icon name="plus" />{{ t('library.follow') }}
        </button>
        <span class="spacer" />
        <button
          v-if="sources?.length"
          class="btn-icon"
          :disabled="syncing"
          :aria-label="t('library.readAll')"
          :title="t('library.readAll')"
          @click="sync()"
        >
          <Icon name="refresh" />
        </button>
      </div>
      <ul v-if="sources?.length" class="split-items">
        <li v-for="source in [null, ...sources]" :key="source?.id ?? 0">
          <button
            class="split-item with-count"
            :aria-current="(source?.id ?? null) === openId"
            @click="openId = source?.id ?? null"
          >
            <span class="name cut" :title="source?.name">{{ source ? source.name : t('library.all') }}</span>
            <span v-if="work(source?.id ?? null)" class="state cue">{{ work(source?.id ?? null) }}</span>
            <span v-else class="state">{{ sizeOf(countsOf(source?.id ?? null)) }}</span>
          </button>
        </li>
      </ul>
    </aside>

    <section class="split-detail" :aria-label="open?.name ?? t('library.all')">
      <div v-if="loadError" class="empty">
        <p role="alert">{{ loadError }}</p>
        <button class="btn-secondary" @click="load">{{ t('common.retry') }}</button>
      </div>
      <div v-else-if="sources && !sources.length" class="empty">
        <h2>{{ t('library.noneTitle') }}</h2>
        <p>{{ t('library.noneBody') }}</p>
        <button class="btn-primary" @click="dialog = 'follow'">{{ t('library.follow') }}</button>
      </div>
      <template v-else-if="sources">
        <header class="detail-head">
          <div>
            <h1 class="cut">{{ open?.name ?? t('library.all') }}</h1>
            <p class="soft">{{ summary }}</p>
          </div>
          <DownloadAll :entries="missing" @outcome="notice = $event" />
          <button
            v-if="ready.length"
            class="btn-play"
            :disabled="status.rbOpen"
            @click="dialog = 'apply'"
          >
            {{ status.rbOpen ? t('status.closeToApply') : t('events.apply', ready.length) }}
          </button>
          <template v-if="open">
            <SpotifyAttributionLink kind="playlist" :spotify-id="open.spotify_playlist_id" />
            <MenuButton :label="t('common.more')">
              <button role="menuitem" :disabled="syncing" @click="sync(open)">
                {{ t('events.refresh') }}
              </button>
              <hr />
              <button class="danger" role="menuitem" @click="dialog = 'unfollow'">
                {{ t('library.unfollow') }}
              </button>
            </MenuButton>
          </template>
        </header>

        <NoticeBar :notice="notice" @close="notice = null" />
        <div v-if="open" class="hint">
          {{ t('tags.ofPlaylist') }}
          <TagPicker
            :model-value="open.tags"
            :catalog="catalog"
            :label="t('tags.add')"
            :suggestion="namesake(open.name, catalog)"
            @update:model-value="(tags) => patch({ tags })"
          />
        </div>

        <GroupFilters v-model="filter" :counts="countsOf(openId)">
          <button class="btn-quiet" :aria-pressed="picked !== null" @click="picked = picked ? null : []">
            {{ t(picked ? 'common.done' : 'common.select') }}
          </button>
        </GroupFilters>

        <div class="table">
          <div class="table-body">
            <div ref="body" class="v-rows" :style="{ height: `${totalSize}px` }">
              <component
                :is="picked ? 'label' : 'div'"
                v-for="{ item, row } in rowItems"
                :key="row.id"
                :ref="measure"
                class="row hover-reveal"
                :data-index="item.index"
                :data-selected="picked?.includes(row.id)"
                :style="rowStyle(item)"
              >
                <input v-if="picked" v-model="picked" type="checkbox" :value="row.id" />
                <TrackLight v-else :status="libraryStatus(row)" :download="stateOf(row)" />
                <span class="title-line">
                  <span class="cut" :title="row.title ?? ''">{{ row.title || t('track.untitled') }}</span>
                  <SpotifyAttributionLink kind="track" :spotify-id="row.spotify_track_id" />
                </span>
                <span class="cut soft" :title="row.artist ?? ''">{{ row.artist }}</span>
                <span v-if="groupOf(libraryStatus(row)) === 'unchecked'" class="cut">
                  {{ stateLabel(libraryStatus(row)) }}
                </span>
                <span v-else-if="row.missing_tags.length" class="cut">+ {{ row.missing_tags.join(', ') }}</span>
                <span v-else class="cut dim">{{ row.tags.join(', ') }}</span>
                <span class="row-actions">
                  <template v-if="picked" />
                  <button v-else-if="row.status === 'ignored'" class="btn-secondary" @click="track(row.id, 'restore')">
                    {{ t('events.restore') }}
                  </button>
                  <FindActions v-else-if="groupOf(row.status) === 'find'" :entry="leadFor(row)" @changed="load">
                    <button role="menuitem" @click="choosing = row">{{ t('library.inCollection') }}</button>
                    <hr />
                    <button role="menuitem" @click="track(row.id, 'ignore')">{{ t('library.ignore') }}</button>
                  </FindActions>
                  <template v-else-if="groupOf(row.status) !== 'left'">
                    <button v-if="row.status === 'conflict'" class="btn-secondary" @click="choosing = row">
                      {{ t('events.choose') }}
                    </button>
                    <MenuButton :label="t('common.more')">
                      <button role="menuitem" @click="tagging = [row]">{{ t('tags.edit') }}</button>
                      <button v-if="row.status === 'matched'" role="menuitem" @click="choosing = row">
                        {{ t('events.otherVersion') }}
                      </button>
                      <button role="menuitem" @click="track(row.id, 'ignore')">{{ t('library.ignore') }}</button>
                    </MenuButton>
                  </template>
                </span>
                <span v-if="note(row)" class="row-note">{{ note(row) }}</span>
              </component>
            </div>
          </div>
        </div>

        <div v-if="picked" class="split-foot">
          <button class="btn-quiet" @click="picked = visible.map((row) => row.id)">
            {{ t('common.selectAll', visible.length) }}
          </button>
          <span class="spacer" />
          <button class="btn-secondary" :disabled="!picked.length" @click="ignorePicked">
            {{ t('library.ignorePicked', picked.length) }}
          </button>
          <button class="btn-primary" :disabled="!picked.length" @click="tagging = pickedTracks">
            {{ t('tags.editPicked', picked.length) }}
          </button>
        </div>
      </template>
    </section>

    <FollowPlaylistModal
      v-if="dialog === 'follow'"
      :followed="(sources ?? []).map((source) => source.spotify_playlist_id)"
      :catalog="catalog"
      @close="dialog = null"
      @added="onFollowed"
    />
    <ApplyLibraryModal
      v-if="dialog === 'apply'"
      :tracks="ready"
      @close="dialog = null"
      @applied="onApplied"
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
.row {
  grid-template-columns: 16px minmax(0, 5fr) minmax(0, 3fr) minmax(0, 2fr) minmax(32px, auto);
}
.split-item.with-count:has(.cue) {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 2px;
}
.row-note {
  grid-column: 2 / -1;
  white-space: pre-line;
}
</style>

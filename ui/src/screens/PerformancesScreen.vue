<script setup lang="ts">
// What was played, one gig at a time, rebuilt from the Rekordbox history. It
// is only ever read, so it also works while Rekordbox plays: the gig in
// progress shows up by itself.
import { computed, onActivated, onBeforeUnmount, onDeactivated, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'

import { api } from '../api/client'
import type {
  PerformanceDetail,
  PerformanceExport,
  PerformanceLive,
  PerformanceSummary,
} from '../api/types'
import EditableTitle from '../components/EditableTitle.vue'
import MenuButton from '../components/MenuButton.vue'
import NoticeBar, { type Notice } from '../components/NoticeBar.vue'
import SpotifyAttributionLink from '../components/SpotifyAttributionLink.vue'
import { capital, formatDate, formatDay, formatShort, formatTime, fromUtc } from '../lib/dates'
import { describeError } from '../lib/errors'
import { useRefreshOnReturn } from '../lib/refresh'
import { useStatusStore } from '../stores/status'

// Two years of real history have a clear gap at 25 tracks: rehearsals and
// tests below, gigs above. Every gig someone cared to name has 48 or more.
const GIG_MIN_TRACKS = 25
const LIVE_POLL_MS = 30_000

const { t } = useI18n()
const status = useStatusStore()

const performances = ref<PerformanceSummary[] | null>(null)
const liveId = ref<number | null>(null)
const selectedId = ref<number | null>(null)
const detail = ref<PerformanceDetail | null>(null)
const filter = ref<'gigs' | 'all'>('gigs')
const loadError = ref('')
const notice = ref<Notice | null>(null)
const creating = ref(false)

const complain = (cause: unknown) => (notice.value = { tone: 'error', text: describeError(cause) })

async function load() {
  try {
    const [list, live] = await Promise.all([
      api.get<{ performances: PerformanceSummary[] }>('/api/performances?hidden=1'),
      api.get<PerformanceLive>('/api/performances/live'),
    ])
    performances.value = list.performances
    liveId.value = live.active ? (live.performance?.id ?? null) : null
    if (!visible.value.some((one) => one.id === selectedId.value))
      selectedId.value = visible.value[0]?.id ?? null
    loadError.value = ''
    await read()
  } catch (cause) {
    loadError.value = describeError(cause)
  }
}
async function read() {
  const id = selectedId.value
  const found = id === null ? null : await api.get<PerformanceDetail>(`/api/performances/${id}`)
  if (id === selectedId.value) detail.value = found
}
function open(id: number) {
  selectedId.value = id
  notice.value = null
  read().catch(complain)
}
useRefreshOnReturn(load)

// a gig in progress grows on screen, without a button
let timer: ReturnType<typeof setInterval> | undefined
const stop = () => clearInterval(timer)
const start = () => {
  stop()
  timer = setInterval(() => void load(), LIVE_POLL_MS)
}
onMounted(start)
onActivated(start)
onDeactivated(stop)
onBeforeUnmount(stop)

const isGig = (one: PerformanceSummary) =>
  !one.hidden && (Boolean(one.name) || one.id === liveId.value || one.track_count >= GIG_MIN_TRACKS)
const gigs = computed(() => performances.value?.filter(isGig) ?? [])
const visible = computed(() => (filter.value === 'gigs' ? gigs.value : (performances.value ?? [])))
const byYear = computed(() => {
  const years = new Map<number, PerformanceSummary[]>()
  for (const one of visible.value) {
    const year = playedAt(one).getFullYear()
    years.set(year, [...(years.get(year) ?? []), one])
  }
  return [...years]
})

const playedAt = (one: PerformanceSummary) =>
  one.played_on ? new Date(`${one.played_on}T12:00`) : fromUtc(one.started_at)
/** Copied from a USB stick: Rekordbox only kept the time of the copy. */
const undated = (one: PerformanceSummary) => Boolean(one.bulk_import) && !one.played_on

function title(one: PerformanceSummary): string {
  if (one.name) return one.name
  const at = playedAt(one)
  /* the day of the copy says little: short, so that the list never cuts it */
  return undated(one)
    ? t('performances.imported', { day: formatShort(at) })
    : capital(formatDay(at))
}
function state(one: PerformanceSummary): string {
  return [
    one.name && (undated(one) ? t('performances.noDate') : formatShort(playedAt(one))),
    t('performances.tracks', one.track_count),
    one.hidden && t('performances.hidden'),
  ]
    .filter(Boolean)
    .join(', ')
}
const summary = computed(() => {
  const one = detail.value
  if (!one) return ''
  const hours = { from: formatTime(fromUtc(one.started_at)), to: formatTime(fromUtc(one.ended_at)) }
  return [
    !undated(one) && capital(formatDate(playedAt(one))),
    !one.bulk_import && t('performances.hours', hours),
    t('performances.tracks', one.track_count),
  ]
    .filter(Boolean)
    .join(', ')
})
const overlaps = computed(
  () => performances.value?.find((one) => one.id === selectedId.value)?.overlaps,
)
const cuts = computed(() => new Map(detail.value?.cuts.map((cut) => [cut.resumed, cut])))

async function change(values: { name?: string; hidden?: boolean; played_on?: string }) {
  notice.value = null
  await api.patch(`/api/performances/${selectedId.value}`, values).catch(complain)
  await load()
}
/** The field reports each date on the way: 0002, 0020 and 0202 before 2026. */
function setDate({ value, validity }: HTMLInputElement) {
  if (validity.valid) void change({ played_on: value })
}
async function createPlaylist() {
  notice.value = null
  creating.value = true
  try {
    const done = await api.post<PerformanceExport>(
      `/api/performances/${selectedId.value}/export-playlist`,
    )
    const streamed = done.spotify_revived + done.spotify_recovered
    notice.value = {
      tone: 'success',
      text: [
        t('performances.created', { n: done.tracks, name: done.playlist, folder: done.folder }, done.tracks),
        streamed && t('performances.streamed', streamed),
        done.skipped_missing && t('performances.skipped', done.skipped_missing),
      ]
        .filter(Boolean)
        .join(' '),
    }
  } catch (cause) {
    complain(cause)
  } finally {
    creating.value = false
  }
}
</script>

<template>
  <div class="split">
    <aside class="split-list">
      <div class="split-head" role="group" :aria-label="t('performances.filters')">
        <button class="filter" :aria-pressed="filter === 'gigs'" @click="filter = 'gigs'">
          {{ t('performances.gigs') }} <span class="n">{{ gigs.length }}</span>
        </button>
        <button class="filter" :aria-pressed="filter === 'all'" @click="filter = 'all'">
          {{ t('performances.all') }} <span class="n">{{ performances?.length ?? 0 }}</span>
        </button>
      </div>
      <div class="split-items">
        <section v-for="[year, list] in byYear" :key="year">
          <h2 class="year">{{ year }}</h2>
          <button
            v-for="one in list"
            :key="one.id"
            class="split-item"
            :class="{ off: one.hidden }"
            :aria-current="one.id === selectedId"
            @click="open(one.id)"
          >
            <span class="name cut">{{ title(one) }}</span>
            <span v-if="one.id === liveId" class="state play">
              {{ t('performances.live', one.track_count) }}
            </span>
            <span v-else class="state cut">{{ state(one) }}</span>
          </button>
        </section>
      </div>
    </aside>

    <div v-if="loadError" class="split-detail">
      <div class="empty">
        <p role="alert">{{ loadError }}</p>
        <button class="btn-secondary" @click="load">{{ t('common.retry') }}</button>
      </div>
    </div>
    <div v-else-if="performances && !performances.length" class="split-detail">
      <div class="empty">
        <h2>{{ t('performances.noneTitle') }}</h2>
        <p>{{ t('performances.noneBody') }}</p>
      </div>
    </div>
    <section v-else-if="detail" class="split-detail" :aria-label="title(detail)">
      <header class="detail-head">
        <div>
          <EditableTitle
            :key="detail.id"
            :title="title(detail)"
            :value="detail.name ?? ''"
            :label="t('performances.rename')"
            @rename="(name) => change({ name })"
          />
          <p class="soft">{{ summary }}</p>
        </div>
        <button class="btn-play" :disabled="status.rbOpen || creating" @click="createPlaylist">
          {{ t(status.rbOpen ? 'status.closeFirst' : creating ? 'performances.creating' : 'performances.create') }}
        </button>
        <MenuButton v-if="detail.hidden || isGig(detail)" :label="t('common.more')">
          <button role="menuitem" @click="change({ hidden: !detail.hidden })">
            {{ t(detail.hidden ? 'performances.show' : 'performances.hide') }}
          </button>
        </MenuButton>
      </header>

      <NoticeBar :notice="notice" @close="notice = null" />
      <p v-if="detail.event && !detail.name" class="hint">
        {{ t('performances.suggestion', detail.event) }}
        <button class="btn-secondary" @click="change({ name: detail.event.name })">
          {{ t('performances.useName', { name: detail.event.name }) }}
        </button>
      </p>
      <p v-if="detail.bulk_import" class="hint">
        {{ t('performances.usb') }}
        <label class="check">
          {{ t('performances.playedOn') }}
          <input
            type="date"
            :value="detail.played_on"
            min="2000-01-01"
            :max="detail.started_at.slice(0, 10)"
            @change="setDate($event.target as HTMLInputElement)"
          />
        </label>
      </p>
      <p v-else-if="overlaps" class="hint">{{ t('performances.overlap') }}</p>

      <div class="table">
        <ol class="table-body" :class="{ timed: !detail.bulk_import }">
          <template v-for="(track, index) in detail.tracks" :key="track.uuid">
            <li v-if="cuts.has(track.played_at)" class="cut-line cue">
              {{
                t('performances.cut', {
                  ended: formatTime(fromUtc(cuts.get(track.played_at)!.ended)),
                  resumed: formatTime(fromUtc(track.played_at)),
                })
              }}
            </li>
            <li class="row hover-reveal">
              <span class="dim">{{ index + 1 }}</span>
              <span v-if="!detail.bulk_import" class="dim">
                {{ formatTime(fromUtc(track.played_at)) }}
              </span>
              <span class="title-line">
                <span class="cut" :title="track.title ?? ''">
                  {{ track.title ?? t('performances.unknownTrack') }}
                </span>
                <SpotifyAttributionLink
                  v-if="track.spotify_track_id"
                  kind="track"
                  :spotify-id="track.spotify_track_id"
                />
              </span>
              <span class="cut soft" :title="track.artist ?? ''">{{ track.artist }}</span>
            </li>
          </template>
        </ol>
      </div>
    </section>
  </div>
</template>

<style scoped>
.year {
  position: sticky;
  top: 0;
  z-index: 1;
  padding: 8px 10px 4px;
  background: var(--bg-side);
  color: var(--text-dim);
  font-size: var(--size-body);
}
.off {
  opacity: 0.6;
}
.table-body {
  margin: 0;
  padding: 0;
  list-style: none;
}
.row {
  grid-template-columns: 26px minmax(0, 5fr) minmax(0, 3fr);
}
.timed .row {
  grid-template-columns: 26px 60px minmax(0, 5fr) minmax(0, 3fr);
}
.row > .dim {
  text-align: right;
}
.cut-line {
  padding: 6px 20px 6px 60px;
}
</style>

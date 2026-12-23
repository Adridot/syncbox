<script setup lang="ts">
// What was played, one gig at a time, rebuilt from the Rekordbox history. It
// is only ever read, so it also works while Rekordbox plays: the gig in
// progress shows up by itself.
import { computed, nextTick, onActivated, onBeforeUnmount, onDeactivated, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'

import { api } from '../api/client'
import type {
  PerformanceDetail,
  PerformanceExport,
  PerformanceExportPlan,
  PerformanceLive,
  PerformanceSummary,
} from '../api/types'
import EditableTitle from '../components/EditableTitle.vue'
import ExportPanel from '../components/ExportPanel.vue'
import Icon from '../components/Icon.vue'
import MenuButton from '../components/MenuButton.vue'
import NoticeBar, { type Notice } from '../components/NoticeBar.vue'
import SpotifyAttributionLink from '../components/SpotifyAttributionLink.vue'
import TrackSleeve from '../components/TrackSleeve.vue'
import { capital, formatDate, formatDay, formatShort, formatTime, fromUtc } from '../lib/dates'
import { describeError } from '../lib/errors'
import { useRefreshOnReturn } from '../lib/refresh'
import { useStatusStore } from '../stores/status'

/** The shortest set worth showing: the user can ask for longer ones, or all. */
const SIZES = [10, 25]
const LIVE_POLL_MS = 30_000

const { t } = useI18n()
const status = useStatusStore()

const performances = ref<PerformanceSummary[] | null>(null)
const liveId = ref<number | null>(null)
const selectedId = ref<number | null>(null)
const detail = ref<PerformanceDetail | null>(null)
/** 0: every set, the hidden ones too */
const atLeast = ref(SIZES[0])
const loadError = ref('')
const notice = ref<Notice | null>(null)
const exporting = ref(false)
const plan = ref<PerformanceExportPlan | null>(null)
const writing = ref(false)
/** by set, the plans sent without an answer: closing the panel forgets none */
const unsettled = ref(new Map<number, PerformanceExportPlan>())
function setUnsettled(id: number, sent: PerformanceExportPlan | null) {
  if (sent) unsettled.value.set(id, sent)
  else unsettled.value.delete(id)
}

const complain = (cause: unknown) => (notice.value = { tone: 'error', text: describeError(cause) })

/* The live poll, a change and the return to the screen can overlap: only the
   last one asked is shown, or an old list would undo what was just done. */
let lists = 0
let details = 0
async function load() {
  const request = ++lists
  try {
    const [list, live] = await Promise.all([
      api.get<{ performances: PerformanceSummary[] }>('/api/performances?hidden=1'),
      api.get<PerformanceLive>('/api/performances/live'),
    ])
    if (request !== lists) return
    performances.value = list.performances
    liveId.value = live.active ? (live.performance?.id ?? null) : null
    if (!writing.value && !list.performances.some((one) => one.id === selectedId.value)) {
      // never another one in its stead without a word
      if (selectedId.value !== null) notice.value = { tone: 'info', text: t('performances.replaced') }
      turnTo(sections.value[0]?.list[0].id ?? null)
    }
    loadError.value = ''
    await read()
  } catch (cause) {
    if (request === lists) loadError.value = describeError(cause)
  }
}
async function read() {
  const request = ++details
  const id = selectedId.value
  const found = id === null ? null : await api.get<PerformanceDetail>(`/api/performances/${id}`)
  if (request === details) detail.value = found
}
/** Nothing of a set outlives it: neither its plan, nor its buttons, that a
    quick click would still find while the other one is read. */
function turnTo(id: number | null) {
  if (id === selectedId.value) return
  stopExport()
  selectedId.value = id
  detail.value = null
}
function open(id: number) {
  turnTo(id)
  notice.value = null
  loadError.value = ''
  read().catch((cause) => (loadError.value = describeError(cause)))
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

/** What the user named or starred, and the one in progress, show at any length. */
const shows = (one: PerformanceSummary, size: number) =>
  !size ||
  (!one.hidden &&
    (Boolean(one.name || one.favorite) || one.id === liveId.value || one.track_count >= size))
const countOf = (size: number) => performances.value?.filter((one) => shows(one, size)).length ?? 0
/** The open one stays: hiding it, or asking for longer sets, can be undone. */
const visible = computed(
  () =>
    performances.value?.filter((one) => shows(one, atLeast.value) || one.id === selectedId.value) ?? [],
)
const size = ref<HTMLSelectElement | null>(null)
/** The button goes away with what it was for: the keyboard goes to the choice. */
function showAll() {
  atLeast.value = 0
  size.value?.focus()
}
const others = computed(() => (performances.value?.length ?? 0) - visible.value.length)
const sections = computed(() => {
  const found = new Map<string, PerformanceSummary[]>([
    [t('performances.now'), []],
    [t('performances.favorites'), []],
  ])
  for (const one of visible.value) {
    const key =
      one.id === liveId.value
        ? t('performances.now')
        : one.favorite
          ? t('performances.favorites')
          : String(playedAt(one).getFullYear())
    found.set(key, [...(found.get(key) ?? []), one])
  }
  return [...found].filter(([, list]) => list.length).map(([title, list]) => ({ title, list }))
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

async function change(values: { name?: string; hidden?: boolean; favorite?: boolean; played_on?: string }) {
  if (!detail.value) return
  const { id } = detail.value
  notice.value = null
  try {
    const { name, hidden, favorite, played_on } =
      await api.patch<PerformanceDetail>(`/api/performances/${id}`, values)
    // at once: reading the list again can wait for titles from Spotify
    lists++
    details++
    const changed = { name, hidden, favorite, played_on }
    performances.value = performances.value?.map((one) => (one.id === id ? { ...one, ...changed } : one)) ?? null
    if (detail.value?.id === id) detail.value = { ...detail.value, ...changed }
  } catch (cause) {
    complain(cause)
  }
  await load()
}
/** The field reports each date on the way: 0002, 0020 and 0202 before 2026. */
function setDate({ value, validity }: HTMLInputElement) {
  if (validity.valid) void change({ played_on: value })
}

/** Rekordbox adds to it at any moment: a plan would not hold. */
const playing = computed(() => status.rbOpen && detail.value?.id === liveId.value)
const stage = ref<HTMLElement | null>(null)
async function startExport() {
  notice.value = null
  exporting.value = true
  await nextTick()
  stage.value?.parentElement?.querySelector<HTMLElement>('.side-panel')?.focus({ preventScroll: true })
}
function stopExport() {
  exporting.value = false
  plan.value = null
}
/** Back to the set, where it was left. */
async function closeExport() {
  // disabling the button during the write can move the focus to the body
  const inside = document.activeElement === document.body || document.activeElement?.closest('.side-panel')
  stopExport()
  await nextTick()
  if (inside) stage.value?.querySelector<HTMLElement>('.next button')?.focus()
}
function onCreated({ playlist, folder, tracks }: PerformanceExport) {
  void closeExport()
  notice.value = { tone: 'success', text: t('performances.created', { n: tracks, name: playlist, folder }, tracks) }
}
/** What the plan does with a play, where it is not simply to include it. */
const marks = computed(
  () =>
    new Map(
      plan.value?.tracks.filter(({ action }) => action !== 'keep').map(({ uuid, action }) => [uuid, action]),
    ),
)
</script>

<template>
  <div class="split">
    <aside class="split-list" :aria-label="t('nav.performances')">
      <div class="split-head">
        <!-- nothing is counted yet: "(0)" would be wrong, and its place is kept -->
        <select
          ref="size"
          v-model.number="atLeast"
          :style="{ visibility: performances ? undefined : 'hidden' }"
          :aria-label="t('performances.filters')"
        >
          <option v-for="least in SIZES" :key="least" :value="least">
            {{ t('performances.atLeast', { size: least, n: countOf(least) }) }}
          </option>
          <option :value="0">{{ t('performances.all', { n: countOf(0) }) }}</option>
        </select>
      </div>
      <div class="split-items">
        <section v-for="{ title: heading, list } in sections" :key="heading">
          <h2 class="year">{{ heading }}</h2>
          <button
            v-for="one in list"
            :key="one.id"
            class="split-item"
            :class="{ off: one.hidden }"
            :aria-current="one.id === selectedId"
            :disabled="writing && one.id !== selectedId"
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
      <div v-if="others" class="split-foot">
        <span class="dim">{{ t('performances.others', others) }}</span>
        <button class="btn-quiet" @click="showAll">{{ t('performances.showAll') }}</button>
      </div>
    </aside>

    <div v-if="!performances || (loadError && !detail)" class="split-detail">
      <div v-if="loadError" class="empty">
        <p role="alert">{{ loadError }}</p>
        <button class="btn-secondary" @click="load">{{ t('common.retry') }}</button>
      </div>
      <p v-else class="empty" role="status">{{ t('common.loading') }}</p>
    </div>
    <div v-else-if="!performances.length" class="split-detail">
      <div class="empty">
        <h2>{{ t('performances.noneTitle') }}</h2>
        <p>{{ t('performances.noneBody') }}</p>
      </div>
    </div>
    <div v-else-if="detail" class="set">
      <section ref="stage" class="split-detail stage" :aria-label="title(detail)">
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
          <button
            class="btn-icon star"
            :aria-pressed="Boolean(detail.favorite)"
            :aria-label="t('performances.favorite')"
            :title="t(detail.favorite ? 'performances.unfavorite' : 'performances.favorite')"
            @click="change({ favorite: !detail.favorite })"
          >
            <Icon name="star" />
          </button>
          <MenuButton :label="t('common.more')">
            <button role="menuitem" @click="change({ hidden: !detail.hidden })">
              {{ t(detail.hidden ? 'performances.show' : 'performances.hide') }}
            </button>
          </MenuButton>
        </header>
        <p v-if="detail.bulk_import" class="hint">
          {{ t('performances.usb') }}
          <label class="check">
            {{ t('performances.playedOn') }}
            <!-- memo: the list is read again every 30 s, and would undo a date
                 that is being typed -->
            <input
              v-memo="[detail.id, detail.played_on]"
              type="date"
              :class="{ unset: !detail.played_on }"
              :value="detail.played_on"
              min="2000-01-01"
              :max="detail.started_at.slice(0, 10)"
              @change="setDate($event.target as HTMLInputElement)"
            />
          </label>
        </p>

        <div class="table">
          <ol :key="detail.id" class="table-body" :class="{ timed: !detail.bulk_import }" tabindex="0" :aria-label="title(detail)" @keydown.esc="exporting && !writing && closeExport()">
            <li class="table-head" aria-hidden="true">
              <span class="end">#</span>
              <span>{{ t('events.column.title') }}</span>
              <span class="artist">{{ t('events.column.artist') }}</span>
              <span v-if="!detail.bulk_import" class="end">{{ t('performances.played') }}</span>
            </li>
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
                <span class="end dim">{{ index + 1 }}</span>
                <span class="track">
                  <TrackSleeve :title="track.title" :artist="track.artist" />
                  <span class="names">
                    <span class="title-line">
                      <span class="cut name" :title="track.title ?? ''">
                        {{ track.title ?? t('performances.unknownTrack') }}
                      </span>
                      <SpotifyAttributionLink
                        v-if="track.spotify_track_id"
                        kind="track"
                        :spotify-id="track.spotify_track_id"
                      />
                      <!-- on the line that is there: no row moves with the panel -->
                      <span v-if="marks.has(track.uuid)" class="mark cue">
                        {{ t(`export.action.${marks.get(track.uuid)}`) }}
                      </span>
                    </span>
                    <span class="artist-under cut dim">{{ track.artist }}</span>
                  </span>
                </span>
                <span class="artist cut dim" :title="track.artist ?? ''">{{ track.artist }}</span>
                <span v-if="!detail.bulk_import" class="end dim">
                  {{ formatTime(fromUtc(track.played_at)) }}
                </span>
              </li>
            </template>
          </ol>
        </div>

        <!-- what can appear by itself goes under the list: reading goes on -->
        <NoticeBar
          class="outcome"
          :notice="loadError ? { tone: 'error', text: loadError } : notice"
          @close="loadError ? (loadError = '') : (notice = null)"
        />
        <p v-if="detail.event && !detail.name" class="hint under">
          {{ t('performances.suggestion', detail.event) }}
          <button class="btn-secondary" @click="change({ name: detail.event.name })">
            {{ t('performances.useName', { name: detail.event.name }) }}
          </button>
        </p>
        <p v-if="overlaps && !detail.bulk_import" class="hint under">{{ t('performances.overlap') }}</p>
        <footer v-if="!exporting" class="next">
          <span class="dim cut">{{ t('performances.playback', detail.tracks.length) }}</span>
          <span class="spacer" />
          <button class="btn-primary" :disabled="playing || status.recoveryPending" @click="startExport">
            <Icon name="review" />
            <span class="cut">{{ t(playing ? 'status.closeFirst' : 'export.prepare') }}</span>
          </button>
        </footer>
      </section>
      <ExportPanel
        v-if="exporting"
        :key="detail.id"
        v-model:plan="plan"
        v-model:writing="writing"
        :sent="unsettled.get(detail.id) ?? null"
        @update:sent="setUnsettled(detail.id, $event)"
        :performance="detail"
        :undated="undated(detail)"
        @close="closeExport"
        @created="onCreated"
      />
    </div>
    <div v-else-if="selectedId === null" class="empty">
      <p>{{ t(visible.length ? 'performances.pickOne' : 'performances.allShort') }}</p>
      <button v-if="!visible.length" class="btn-secondary" @click="showAll">{{ t('performances.showAll') }}</button>
    </div>
    <p v-else class="empty late" role="status">{{ t('common.loading') }}</p>
  </div>
</template>

<style scoped>
.set {
  display: flex;
  min-width: 0;
  min-height: 0;
}
.split-head select {
  flex: 1;
}
.split-foot {
  justify-content: space-between;
}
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
.star[aria-pressed='true'] {
  color: var(--cue);
}
.star[aria-pressed='true'] .icon {
  fill: currentColor;
}
ol {
  margin: 0;
  padding: 0;
  list-style: none;
}
ol:focus-visible {
  outline-offset: -2px;
}
.table-head,
.row {
  grid-template-columns: 26px minmax(0, 1.9fr) minmax(0, 1fr);
}
.timed > .table-head,
.timed > .row {
  grid-template-columns: 26px minmax(0, 1.9fr) minmax(0, 1fr) 62px;
}
@container (max-width: 670px) {
  .table-head,
  .row {
    grid-template-columns: 26px minmax(0, 1fr);
  }
  .timed > .table-head,
  .timed > .row {
    grid-template-columns: 26px minmax(0, 1fr) 62px;
  }
}
.mark {
  flex: none;
  margin-left: auto;
  padding-left: 8px;
  font-size: var(--size-small);
}
.cut-line {
  padding: 6px 20px 6px 60px;
}
.under {
  padding: 8px 20px;
  border-top: 1px solid var(--line);
}
/* most sets are there before it would be read */
.late {
  animation: late 0s 300ms backwards;
}
@keyframes late {
  from {
    visibility: hidden;
  }
}
</style>

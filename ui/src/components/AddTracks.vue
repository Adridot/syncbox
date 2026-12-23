<script setup lang="ts">
// Paste one or several links, press Return: a single track goes straight into
// the event, an album or a playlist asks which tracks to take. The engine
// resolves the links and remembers them; the ones it refuses wait here to be
// corrected, so nothing is lost by leaving.
import { computed, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'

import { ApiError, api } from '../api/client'
import type { EventLinkImport, LinkImportEntry } from '../api/types'
import { describeError, explain } from '../lib/errors'
import { fromSpotify, isLink, linksIn } from '../lib/links'
import { trackName } from '../lib/tracks'
import { type PendingLink, usePlaceStore } from '../stores/place'
import { useStatusStore } from '../stores/status'
import Icon from './Icon.vue'

interface PastedLink {
  url: string
  /** what the user makes of it when it is refused */
  draft: string
  token: string
  import: EventLinkImport | null
  selected: string[]
  /** add back the tracks that were removed from the event */
  readd: boolean
  choice: boolean
  code: string
  error: string
  /** pasted before: shown again, and not announced again */
  kept: boolean
}

const props = defineProps<{ eventId: number }>()
/** how many so far for what was pasted, and whether they are the first */
const emit = defineEmits<{ added: [n: number, first: boolean] }>()
const { t } = useI18n()
const status = useStatusStore()
const place = usePlaceStore()

const root = `/api/events/${props.eventId}/link-imports`
const text = ref('')
const field = ref<HTMLInputElement | null>(null)
const links = ref<PastedLink[]>([])
let gone = false

const POLL_MS = 500
const INACTIVE = ['removed', 'ignored', 'removed_upstream']
const wasRemoved = (entry: LinkImportEntry) => INACTIVE.includes(entry.existing_status ?? '')
const entriesOf = (link: PastedLink) => link.import?.manifest?.entries ?? []
const isWaiting = (link: PastedLink) =>
  !link.error && !link.choice && link.import?.state !== 'ready'
const canAdd = (link: PastedLink, entry: LinkImportEntry) =>
  entry.available &&
  !entry.repeated &&
  (!entry.existing_status || (link.readd && wasRemoved(entry)))
const addable = (link: PastedLink) => entriesOf(link).filter((entry) => canAdd(link, entry))
const toAdd = (link: PastedLink) =>
  link.selected.filter((key) => addable(link).some((entry) => entry.entry_key === key))
const pickAll = (link: PastedLink) =>
  (link.selected = toAdd(link).length ? [] : addable(link).map((entry) => entry.entry_key))
const waiting = computed(() => links.value.filter(isWaiting).length)

function pasted(url: string, known: EventLinkImport | null = null, token?: string): PastedLink {
  return reactive({
    url,
    draft: url,
    token: token ?? crypto.randomUUID(),
    import: known,
    kept: !!(known || token),
    selected: [],
    readd: false,
    choice: false,
    code: '',
    error: '',
  })
}

function fail(link: PastedLink, cause: unknown) {
  link.code = cause instanceof ApiError ? cause.message : String(cause)
  // the engine went back to a backup: only the address is left to try again
  if (cause instanceof ApiError && cause.status === 404) link.import = null
  link.choice = link.code === 'video_or_playlist_choice_required'
  link.error = link.choice ? '' : describeError(cause)
}

function refused(link: PastedLink, code: string | null) {
  link.code = code ?? 'provider_metadata_unavailable'
  link.error = explain(link.code) ?? link.code
}

/** Follow one link until the engine knows what is behind it. */
async function resolve(link: PastedLink, direct: boolean, choice?: 'track' | 'playlist') {
  // left: it is kept, and shown on return. Or taken out while it waited.
  if (gone || !links.value.includes(link)) return
  link.error = link.code = ''
  link.choice = false
  try {
    let current: EventLinkImport =
      link.import ??
      (await api.post(root, { url: link.url, request_token: link.token, choice }))
    // the answer of an earlier attempt was lost: the engine had it all along
    if (links.value.some((other) => other !== link && other.import?.id === current.id))
      return forget(link)
    // a link restored from the list has no content yet: read it once at least
    for (;;) {
      current = await api.get<EventLinkImport>(`${root}/${current.id}`)
      link.import = current
      if (current.state !== 'queued' && current.state !== 'resolving') break
      await new Promise((next) => setTimeout(next, POLL_MS))
      if (gone) return
    }
    if (gone) return
    if (current.state === 'committed' || current.state === 'dismissed') {
      forget(link)
      if (direct && current.result?.added) report(current.result.added)
      return
    }
    if (current.state === 'failed') return refused(link, current.error)
    // one track, asked for by its link: even if it was removed before
    const [only, ...others] = entriesOf(link)
    if (only && !others.length) link.readd = wasRemoved(only)
    link.selected = addable(link).map((entry) => entry.entry_key)
    if (direct && !others.length && link.selected.length) await add(link)
  } catch (cause) {
    fail(link, cause)
  }
}

/** One after the other, whatever is pasted meanwhile: single tracks enter the
    event in the order of their links. A list waits for its confirmation. */
let queue = Promise.resolve()
let queued = 0
let landed = 0
function follow(steps: Array<() => Promise<void>>) {
  for (const step of steps) {
    queued += 1
    queue = queue.then(step).finally(() => {
      queued -= 1
      if (!queued) landed = 0
    })
  }
}
/** What was pasted together is counted together. */
function report(n: number) {
  const first = !landed
  if (queued) landed += n
  emit('added', queued ? landed : n, first)
}
function submit() {
  const steps: Array<() => Promise<void>> = []
  for (const url of linksIn(text.value)) {
    const shown = links.value.find((link) => link.url === url)
    if (!shown) {
      const link = pasted(url)
      links.value.push(link)
      steps.push(() => resolve(link, true))
    } else if (shown.error) steps.push(() => retry(shown)) // pasted again: tried again
  }
  text.value = ''
  follow(steps)
}
/** The same address is tried again; another one takes its place in the list. */
function correct(link: PastedLink) {
  const urls = linksIn(link.draft)
  if (!urls.length) return
  field.value?.focus() // the field that had the keyboard goes away
  if (urls.length === 1 && urls[0] === link.url) return void retry(link)
  const added = urls.map((url) => pasted(url))
  links.value.splice(links.value.indexOf(link), 0, ...added)
  void dismiss(link)
  follow(added.map((one) => () => resolve(one, true)))
}

async function add(link: PastedLink) {
  const keys = toAdd(link)
  try {
    const result = await api.post<{ added: number }>(`${root}/${link.import?.id}/commit`, {
      selected_keys: keys,
      readd_keys: entriesOf(link)
        .filter((entry) => wasRemoved(entry) && keys.includes(entry.entry_key))
        .map((entry) => entry.entry_key),
    })
    forget(link)
    report(result.added)
  } catch (cause) {
    fail(link, cause)
  }
}

async function retry(link: PastedLink) {
  // closed, or already tried again, while it waited for its turn
  if (!links.value.includes(link) || !link.error) return
  link.error = ''
  link.kept = false
  try {
    if (link.import?.state === 'failed')
      link.import = await api.post(`${root}/${link.import.id}/retry`)
    await resolve(link, true)
  } catch (cause) {
    fail(link, cause)
  }
}

/** What the engine has is kept by its identifier alone. A text without any
    link, a password pasted by mistake for instance, is not written down. */
const saved = computed(() =>
  JSON.stringify(
    links.value.flatMap(({ url, token, import: known }): PendingLink[] =>
      known ? [{ importId: known.id }] : isLink(url) ? [{ url, token }] : [],
    ),
  ),
)
/** not before the kept ones are back: an empty list would replace them */
const restored = ref(false)
watch([saved, restored], () => {
  if (restored.value) place.keepLinks(props.eventId, JSON.parse(saved.value))
})
const forget = (link: PastedLink) => {
  links.value = links.value.filter((other) => other !== link)
}
watch(
  () => place.spotifyLeft,
  () => (links.value = links.value.filter((link) => !fromSpotify(link.url))),
)
async function dismiss(link: PastedLink) {
  forget(link)
  if (link.import) await api.delete(`${root}/${link.import.id}`).catch(() => {})
}

/** A single track that cannot be added says why instead of showing a list. */
function singleNote(link: PastedLink): string {
  const [entry] = entriesOf(link)
  const track = trackName(entry ?? {}) || link.url
  return t(entry?.existing_status ? 'addTracks.alreadyThere' : 'addTracks.unavailable', { track })
}

onMounted(async () => {
  // the event itself reports an unreachable engine; what this Mac keeps is
  // shown all the same, and what is pasted meanwhile is kept as well
  const { imports } = await api
    .get<{ imports: EventLinkImport[] }>(root)
    .catch(() => ({ imports: [] }))
  const known = new Map(
    imports
      .filter((row) => ['queued', 'resolving', 'ready', 'failed'].includes(row.state))
      .map((row) => [row.id, pasted(row.canonical_url, row)]),
  )
  // in the order they were pasted, those the engine never took included
  const open: PastedLink[] = []
  for (const one of place.events[props.eventId]?.links ?? []) {
    const link = 'url' in one ? pasted(one.url, null, one.token) : known.get(one.importId)
    if (link) open.push(link)
    if ('importId' in one) known.delete(one.importId)
  }
  open.push(...known.values())
  links.value.unshift(...open)
  restored.value = true
  // pasted earlier: shown again, never added behind the user's back, and
  // apart from the queue, which only what is pasted now has to wait for
  for (const link of open) {
    if (link.import?.state === 'failed') refused(link, link.import.error)
    else if (link.import) void resolve(link, false)
  }
  for (const link of open) if (!link.import) await resolve(link, false)
})
onUnmounted(() => (gone = true))
</script>

<template>
  <section class="add">
    <div class="line">
      <form v-if="!status.recoveryPending" @submit.prevent="submit">
        <span class="icon-field">
          <Icon name="link" />
          <input
            ref="field"
            v-model="text"
            :placeholder="t('addTracks.placeholder')"
            :aria-label="t('addTracks.label')"
            autocomplete="off"
            :spellcheck="false"
          />
        </span>
        <button v-if="text.trim()" class="btn-secondary" type="submit">
          {{ t('addTracks.add') }}
        </button>
      </form>
      <!-- the search of the list, a field of its own on the same line -->
      <slot />
    </div>

    <div v-if="waiting" class="pasted dim" role="status">{{ t('addTracks.waiting', waiting) }}</div>

    <template v-for="link in status.recoveryPending ? [] : links" :key="link.token">
      <div v-if="link.choice" class="pasted">
        <span class="cut">{{ t('addTracks.choice') }}</span>
        <button class="btn-secondary" @click="resolve(link, true, 'track')">
          {{ t('addTracks.thisVideo') }}
        </button>
        <button class="btn-secondary" @click="resolve(link, true, 'playlist')">
          {{ t('addTracks.wholePlaylist') }}
        </button>
        <button class="btn-icon" :aria-label="t('addTracks.discard', { url: link.url })" @click="dismiss(link)">
          <Icon name="close" />
        </button>
      </div>

      <div v-else-if="link.error" class="pasted refused">
        <form @submit.prevent="correct(link)">
          <label class="stop" :for="`link-${link.token}`" :role="link.kept ? undefined : 'alert'">
            {{ link.error }}
          </label>
          <input
            :id="`link-${link.token}`"
            v-model="link.draft"
            aria-invalid="true"
            autocomplete="off"
            :spellcheck="false"
          />
          <button
            class="btn-secondary"
            type="button"
            :disabled="!link.draft.trim()"
            :aria-label="`${t('common.retry')} ${link.url}`"
            @click="correct(link)"
          >
            {{ t('common.retry') }}
          </button>
        </form>
        <router-link
          v-if="/web_audio|component|authentication_required/.test(link.code)"
          class="btn-secondary"
          to="/settings/accounts"
        >
          {{ t('addTracks.settings') }}
        </router-link>
        <button class="btn-icon" :aria-label="t('addTracks.discard', { url: link.url })" @click="dismiss(link)">
          <Icon name="close" />
        </button>
      </div>

      <template v-else-if="link.import?.state === 'ready' && link.import.manifest">
        <div class="pasted">
          <span v-if="entriesOf(link).length === 1 && !addable(link).length" class="cut">
            {{ singleNote(link) }}
          </span>
          <template v-else>
            <span class="cut">
              <b>{{ link.import.manifest.title }}</b>
              {{ t('addTracks.found', entriesOf(link).length) }}
            </span>
            <label v-if="entriesOf(link).length > 1 && entriesOf(link).some(wasRemoved)" class="check">
              <input v-model="link.readd" type="checkbox" />{{ t('addTracks.readd') }}
            </label>
            <button class="btn-secondary" :disabled="!toAdd(link).length" @click="add(link)">
              {{ t('addTracks.addSelected', toAdd(link).length) }}
            </button>
          </template>
          <button class="btn-icon" :aria-label="t('addTracks.discard', { url: link.url })" @click="dismiss(link)">
            <Icon name="close" />
          </button>
        </div>
        <ul v-if="entriesOf(link).length > 1">
          <li v-if="addable(link).length > 1">
            <label class="check">
              <input
                type="checkbox"
                :checked="toAdd(link).length > 0"
                :indeterminate="toAdd(link).length > 0 && toAdd(link).length < addable(link).length"
                @change="pickAll(link)"
              />
              {{ t('common.selectAll', addable(link).length) }}
            </label>
          </li>
          <li v-for="entry in entriesOf(link)" :key="entry.entry_key">
            <label class="check">
              <input
                v-model="link.selected"
                type="checkbox"
                :value="entry.entry_key"
                :disabled="!canAdd(link, entry)"
              />
              <span class="cut">{{ trackName(entry) || entry.url }}</span>
              <span v-if="!entry.available" class="dim">{{ t('addTracks.notAvailable') }}</span>
              <span v-else-if="entry.repeated" class="dim">{{ t('addTracks.repeated') }}</span>
              <span v-else-if="wasRemoved(entry)" class="dim">{{ t('addTracks.removed') }}</span>
              <span v-else-if="entry.existing_status" class="dim">{{ t('addTracks.present') }}</span>
            </label>
          </li>
        </ul>
      </template>
    </template>
  </section>
</template>

<style scoped>
.add {
  padding: 0 20px 10px;
  max-height: 36%;
  overflow-y: auto;
  overscroll-behavior: contain;
}
.line,
form {
  display: flex;
  gap: 8px;
}
form,
form .icon-field {
  flex: 1;
  min-width: 0;
}
.line {
  padding: 2px 3px 3px;
  margin: 0 -3px -3px;
}
.line input {
  min-height: 34px;
}
.pasted {
  display: flex;
  align-items: center;
  gap: 8px;
  min-height: 34px;
  padding-top: 6px;
}
.pasted > :first-child {
  flex: 1;
  min-width: 0;
  overflow-wrap: anywhere;
}
.pasted:has(form) {
  align-items: flex-end; /* the buttons go with the field, not with the reason */
}
.pasted form {
  flex-wrap: wrap;
  align-items: center;
}
.pasted label.stop {
  flex: 1 0 100%;
}
.pasted form input {
  flex: 1;
  min-width: 0;
}
ul {
  max-height: 216px;
  margin: 4px 0 0;
  padding: 6px 10px;
  border: 1px solid var(--line);
  border-radius: var(--radius);
  list-style: none;
  overflow-y: auto;
}
li .cut {
  flex: 1;
}
</style>

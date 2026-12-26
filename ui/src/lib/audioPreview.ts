import { ref, shallowRef } from 'vue'

import { api, BASE_URL } from '../api/client'

/** One recording, as described by a library row, an event, a play, a local
 * candidate or a Deezer search result. Paths never cross the playback API. */
export interface PreviewTrack {
  title: string | null
  artist: string | null
  cover_url?: string | null
  id?: number | string
  uuid?: string
  content_id?: string | null
  event_id?: number
  source_id?: number
  status?: string
  prior_status?: string | null
  scope?: string
  tag_status?: string
  unreachable?: unknown
  staging_file_path?: string | null
  review_identity?: string | null
  source_provider?: string | null
  source_item_id?: string | null
  preview_url?: string | null
  spotify_track_id?: string | null
  source_url?: string | null
}

type Target = { key: string; local: boolean; src?: string; deezer?: string }

function local(scope: string, id: string | number): Target {
  const key = `${scope}/${encodeURIComponent(id)}`
  return { key, local: true, src: `${BASE_URL}/api/previews/local/${key}` }
}

export function previewFor(track: PreviewTrack): Target | null {
  const status = ['ignored', 'removed_upstream'].includes(track.status ?? '')
    ? track.prior_status : track.status
  // A streaming play has a Rekordbox content ID too, but no local media.
  if (track.uuid && track.spotify_track_id) return null
  if (status === 'ready' && track.staging_file_path && track.id != null) {
    if (track.event_id != null) return local('event', track.id)
    if (track.source_id != null) return local('library', track.id)
  }
  // An ambiguous match is a suggestion, never a playable association.
  if (track.content_id && !track.unreachable && track.scope !== 'collection' && track.tag_status !== 'missing_link' &&
      (!status || ['matched', 'applied', 'imported'].includes(status)) &&
      !(status === 'matched' && track.status === 'matched' && track.review_identity === null)) {
    return local('collection', track.content_id)
  }
  if (track.preview_url && track.id != null)
    return { key: `deezer/${track.id}`, local: false, src: track.preview_url }
  if (track.source_provider === 'deezer' && track.source_item_id && /^\d+$/.test(track.source_item_id))
    return { key: `deezer/${track.source_item_id}`, local: false, deezer: track.source_item_id }
  return null
}

const LIMIT = 30
const current = shallowRef<{ target: Target; title: string } | null>(null)
const failed = ref(false)
const progress = ref(0)
let audio: HTMLAudioElement | null = null

function release() {
  const previous = audio
  audio = null
  if (previous) {
    previous.pause()
    previous.removeAttribute('src')
    previous.load()
  }
}

function stop() {
  current.value = null
  progress.value = 0
  failed.value = false
  release()
}

async function toggle(target: Target, title: string) {
  const same = current.value?.target.key === target.key && !failed.value
  stop()
  if (same) return
  const request = { target, title }
  current.value = request
  const active = () => current.value === request
  const fail = () => {
    if (!active()) return
    failed.value = true
    release()
  }
  try {
    const src = target.src ?? (await api.get<{ url: string }>(`/api/previews/deezer/${target.deezer}`)).url
    if (!active()) return
    if (!target.local) {
      const url = new URL(src)
      if (url.protocol !== 'https:' || url.username || url.password || url.port ||
          !/\.(dzcdn\.net|deezer\.com)$/.test(url.hostname)) return fail()
    }
    const player = new Audio()
    audio = player
    if (target.local) player.crossOrigin = 'anonymous'
    player.onended = () => { if (active()) stop() }
    player.onerror = fail
    player.ontimeupdate = () => {
      if (!active()) return
      progress.value = player.currentTime / Math.min(player.duration || LIMIT, LIMIT)
      if (player.currentTime >= LIMIT) stop()
    }
    player.src = src
    await player.play()
  } catch {
    fail()
  }
}

export function useAudioPreview() {
  return { current, failed, progress, toggle, stop }
}

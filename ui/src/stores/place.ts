/* Where the user was: the event, the track they were on, and, until the app
   quits, what they were searching for. Never what they were about to write. */

import { defineStore } from 'pinia'

import type { EventSummary, EventTrack, PlaylistChange } from '../api/types'
import type { WorkFilter } from '../lib/eventWork'
import { fromSpotify } from '../lib/links'

/** A pasted link, until its tracks are in the event: the identifier the engine
    gave it, or, as long as it has none, the only copy of its address. */
export type PendingLink = { importId: string } | { url: string; token: string }
interface Remembered {
  /** the engine may give the number of a deleted event to a new one */
  created_at: string
  name: string
  track: { id: number; source: string | null; title: string | null } | null
  links?: PendingLink[]
}
interface Saved {
  last: number | null
  /** the tags of playlists that looked wrong, and that the user keeps */
  confirmed?: string[]
  /** the ones not settled yet, with the tag their tracks share: a question
      that was asked stays until it is answered */
  doubted?: Record<string, string>
  events: Record<number, Remembered>
}
export interface View {
  filter: WorkFilter
  query: string
  scroll: { id: number; delta: number } | null
  /** what the last reading of its playlist moved, still to look at */
  changes?: PlaylistChange[]
}

const KEY = 'syncbox.place'
const sourceOf = (track: EventTrack) => track.source_url ?? track.spotify_track_id

function read(): Saved {
  try {
    const saved = JSON.parse(localStorage.getItem(KEY) ?? '')
    if (saved?.events) return saved
  } catch {
    /* nothing kept yet, or not readable: start from the first event */
  }
  return { last: null, events: {} }
}

export const usePlaceStore = defineStore('place', {
  state: () => ({
    confirmed: [] as string[],
    doubted: {} as Record<string, string>,
    ...read(),
    views: {} as Record<number, View>,
    /** Reports, selections and pending reviews belong to one collection. */
    collectionRevision: 0,
    /** ticks when Spotify is disconnected: what is on screen forgets it too */
    spotifyLeft: 0,
  }),
  actions: {
    afterRestore() {
      this.collectionRevision += 1
      this.views = {}
    },
    save() {
      try {
        const { last, events, confirmed, doubted } = this
        localStorage.setItem(KEY, JSON.stringify({ last, events, confirmed, doubted }))
      } catch {
        /* full or refused: the place is lost at the next launch, nothing else */
      }
    },
    /** The event to reopen among those that exist, or the name of the one that
        is gone: another one is never opened in its stead. */
    reopen(events: EventSummary[]): { id: number | null; gone: string } {
      const was = this.last === null ? undefined : this.events[this.last]
      if (!was) return { id: events[0]?.id ?? null, gone: '' }
      const found = events.some(
        (event) => event.id === this.last && event.created_at === was.created_at,
      )
      return found ? { id: this.last, gone: '' } : { id: null, gone: was.name }
    },
    /** `event` is on screen; what is known of the events that left goes. */
    visit(event: EventSummary, events: EventSummary[]) {
      const known = Object.fromEntries(events.map((one) => [one.id, one.created_at]))
      for (const [id, { created_at }] of Object.entries(this.events))
        if (known[Number(id)] !== created_at) this.forget(Number(id))
      const { track = null, links } = this.events[event.id] ?? {}
      this.events[event.id] = { created_at: event.created_at, name: event.name, track, links }
      this.last = event.id
      this.save()
    },
    doubtTag(key: string, instead: string) {
      if (this.doubted[key] === instead) return
      this.doubted[key] = instead
      this.save()
    },
    confirmTag(key: string) {
      this.confirmed.push(key)
      delete this.doubted[key]
      this.save()
    },
    /** A playlist is not followed any more: what was said of its tags goes. */
    forgetTags(prefix: string) {
      this.confirmed = this.confirmed.filter((key) => !key.startsWith(prefix))
      for (const key of Object.keys(this.doubted)) if (key.startsWith(prefix)) delete this.doubted[key]
      this.save()
    },
    forget(id: number) {
      delete this.events[id]
      delete this.views[id]
      if (this.last === id) this.last = null
      this.save()
    },
    keepLinks(eventId: number, links: PendingLink[]) {
      const event = this.events[eventId]
      if (!event) return
      event.links = links
      this.save()
    },
    /** Disconnecting Spotify removes its addresses from here as well. */
    forgetSpotify() {
      this.spotifyLeft += 1 // first: what is on screen must not write it again
      this.forgetTags('')
      for (const event of Object.values(this.events)) {
        event.links = event.links?.filter((link) => !('url' in link && fromSpotify(link.url)))
        // found again by its title, as the engine does not know it either
        if (event.track?.source && fromSpotify(event.track.source)) event.track.source = null
      }
      this.save()
    },
    stay(eventId: number, track: EventTrack | null) {
      const event = this.events[eventId]
      if (!event) return
      event.track = track && { id: track.id, source: sourceOf(track), title: track.title }
      this.save()
    },
    /** The track the user was on, or the title of the one that is gone. */
    trackIn(eventId: number, tracks: EventTrack[]): { id: number | null; gone: string } {
      const was = this.events[eventId]?.track
      if (!was) return { id: null, gone: '' }
      const same = tracks.find(
        (track) =>
          track.id === was.id &&
          track.status !== 'removed' &&
          (was.source ? sourceOf(track) === was.source : track.title === was.title),
      )
      return same ? { id: same.id, gone: '' } : { id: null, gone: was.title || '…' }
    },
  },
})

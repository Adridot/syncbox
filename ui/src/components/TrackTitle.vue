<script setup lang="ts">
// The sleeve and the names of a track in a list. Where the room is short, the
// artist goes under the title (base.css).
import type { MissingEntry } from '../api/types'
import SpotifyAttributionLink from './SpotifyAttributionLink.vue'
import TrackSleeve from './TrackSleeve.vue'

type Named = Pick<MissingEntry, 'title' | 'artist'>
defineProps<{
  track: Named & { cover_url?: string | null; spotify_track_id?: string | null }
  /** what it is called here, when that is not what was asked for */
  shown?: Named
  /** without a title */
  unnamed: string
  /** the link is reached with Tab from the active row only */
  linkTab?: number
}>()
</script>

<template>
  <span class="track">
    <TrackSleeve :title="track.title" :artist="track.artist" :cover="track.cover_url" />
    <span class="names">
      <span class="title-line">
        <span class="cut name" :title="(shown ?? track).title ?? ''">{{ (shown ?? track).title || unnamed }}</span>
        <SpotifyAttributionLink
          v-if="track.spotify_track_id"
          kind="track"
          :spotify-id="track.spotify_track_id"
          :tabindex="linkTab"
        />
        <slot />
      </span>
      <span class="artist-under cut dim">{{ (shown ?? track).artist }}</span>
    </span>
  </span>
</template>

<script setup lang="ts">
// The sleeve and the names of a track in a list. Where the room is short, the
// artist goes under the title (base.css).
import type { PreviewTrack } from '../lib/audioPreview'
import SpotifyAttributionLink from './SpotifyAttributionLink.vue'
import PreviewSleeve from './PreviewSleeve.vue'

type Named = Pick<PreviewTrack, 'title' | 'artist'>
defineProps<{
  track: PreviewTrack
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
    <PreviewSleeve :track="track" :tab="linkTab" />
    <span class="names">
      <span class="title-line">
        <span class="cut name" :title="(shown ?? track).title ?? ''">{{ (shown ?? track).title || unnamed }}</span>
        <SpotifyAttributionLink
          v-if="track.spotify_track_id"
          kind="track"
          :spotify-id="track.spotify_track_id"
          :tabindex="linkTab"
        />
        <SpotifyAttributionLink
          v-else-if="track.source_url && track.source_provider"
          :source-url="track.source_url"
          :tabindex="linkTab"
        />
        <slot />
      </span>
      <span class="artist-under cut dim" :title="(shown ?? track).artist ?? ''">{{ (shown ?? track).artist }}</span>
    </span>
  </span>
</template>

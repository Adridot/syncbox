<script setup lang="ts">
// Keep the same landmark in the sidebar and the playlist heading, even when
// the list is filtered or sorted by outstanding work.
import type { Source } from '../api/types'
import Icon from './Icon.vue'
import TrackSleeve from './TrackSleeve.vue'

defineProps<{ source?: Source | null; sources: Source[] }>()
</script>

<template>
  <span class="art" aria-hidden="true">
    <TrackSleeve v-if="source" :title="source.name" :artist="null" :cover="source.cover_url" />
    <span v-else-if="sources.length >= 4" class="mosaic">
      <TrackSleeve
        v-for="one in sources.slice(0, 4)"
        :key="one.id"
        :title="one.name"
        :artist="null"
        :cover="one.cover_url"
      />
    </span>
    <Icon v-else name="library" />
  </span>
</template>

<style scoped>
.art {
  display: grid;
  place-items: center;
  width: var(--art-size, 36px);
  aspect-ratio: 1;
  flex: none;
  overflow: hidden;
  border-radius: 4px;
  color: var(--play);
  background: var(--bg-well);
}
.mosaic {
  width: 100%;
  height: 100%;
  display: grid;
  grid-template: repeat(2, 1fr) / repeat(2, 1fr);
}
.art .sleeve {
  width: 100%;
  height: 100%;
  min-width: 0;
  min-height: 0;
  border-radius: 0;
  box-shadow: none;
}
</style>

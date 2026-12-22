<script setup lang="ts">
// The event at a glance, like the pads of a sampler: one light per track, in
// the order of the event. Green once it is in Rekordbox.
import type { Tone } from '../lib/tracks'

defineProps<{ tones: Tone[]; label: string }>()
</script>

<template>
  <div v-if="tones.length" class="strip" role="img" :aria-label="label" :data-dense="tones.length > 120">
    <i v-for="(tone, index) in tones" :key="index" :data-tone="tone" />
  </div>
</template>

<style scoped>
.strip {
  display: flex;
  gap: 2px;
  margin: 0 20px 12px;
}
.strip[data-dense='true'] {
  gap: 0;
}
.strip i {
  flex: 1;
  max-width: 16px;
  height: 12px;
  border-radius: 2px;
  background: var(--text-soft);
  transition: background 0.3s;
}
.strip[data-dense='true'] i {
  border-radius: 0;
}
.strip [data-tone='done'] {
  background: var(--play);
}
.strip [data-tone='todo'],
.strip [data-tone='busy'] {
  background: var(--cue);
}
.strip [data-tone='busy'] {
  animation: cue 0.9s steps(2, jump-none) infinite;
}
.strip [data-tone='off'] {
  background: var(--bg-high);
}
</style>

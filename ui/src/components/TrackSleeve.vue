<script setup lang="ts">
// The artwork of a track when its source gives one. Without it, or when it does
// not load, a drawing made here: the same one for the same recording across
// events and filters, even if the track has a different row number.
import { computed, ref, watch } from 'vue'

const props = defineProps<{
  title: string | null
  artist: string | null
  cover?: string | null
}>()
const broken = ref(false)
watch(
  () => props.cover,
  () => (broken.value = false),
)
const inks = [
  ['#453668', '#f09778'],
  ['#244957', '#7edbc7'],
  ['#683653', '#ff9fa4'],
  ['#353b62', '#a8bbfb'],
  ['#734839', '#f1c87b'],
  ['#41426d', '#d2adf8'],
  ['#1e5361', '#82c6ed'],
]
const sleeve = computed(() => {
  const name = [props.artist, props.title].join(' ').normalize('NFC')
  let seed = 0
  for (const char of name) seed = (seed * 31 + char.charCodeAt(0)) >>> 0
  const [paper, ink] = inks[seed % inks.length]
  return { paper, ink, pattern: (seed >>> 12) % 6, flipped: seed % 2 }
})
</script>

<template>
  <img
    v-if="cover && !broken"
    class="sleeve"
    :src="cover"
    width="30"
    height="30"
    alt=""
    loading="lazy"
    decoding="async"
    referrerpolicy="no-referrer"
    @error="broken = true"
  />
  <svg v-else class="sleeve" viewBox="0 0 32 32" width="30" height="30" aria-hidden="true">
    <rect width="32" height="32" :fill="sleeve.paper" />
    <g :fill="sleeve.ink" :transform="sleeve.flipped ? 'translate(32 0) scale(-1 1)' : undefined">
      <g v-if="sleeve.pattern === 0">
        <circle cx="21" cy="12" r="7" />
        <path d="M0 26 13 14l19 14v4H0Z" fill="#141623" />
        <path d="M0 32 24 20l8 3v9Z" />
      </g>
      <g v-else-if="sleeve.pattern === 1">
        <path d="m-4 28 20-30m-12 34L24 2M12 34 32 4m-12 32L40 6" :stroke="sleeve.ink" stroke-width="4" />
        <circle cx="16" cy="16" r="7" fill="#181923" />
        <circle cx="16" cy="16" r="2" />
      </g>
      <g v-else-if="sleeve.pattern === 2">
        <circle cx="10" cy="21" r="14" />
        <circle cx="21" cy="11" r="10" fill="#171a27" />
        <circle cx="21" cy="11" r="5" />
      </g>
      <g v-else-if="sleeve.pattern === 3">
        <path d="M0 18 16 0l16 18v7L16 7 0 25Z" />
        <path d="M0 32 16 14l16 18Z" fill="#151824" />
        <circle cx="16" cy="25" r="4" />
      </g>
      <g v-else-if="sleeve.pattern === 4">
        <circle cx="16" cy="16" r="13" />
        <path d="M3 16h26M2 20h28M3 24h26M7 28h18" :stroke="sleeve.paper" stroke-width="2" />
      </g>
      <g v-else>
        <circle cx="16" cy="16" r="12" fill="#171a27" />
        <path d="M16 4a12 12 0 1 1 0 24Z" />
        <circle cx="16" cy="16" r="5" :fill="sleeve.paper" />
        <circle cx="16" cy="16" r="2" fill="#f3eee6" />
      </g>
    </g>
  </svg>
</template>

<style scoped>
.sleeve {
  flex: none;
  object-fit: contain;
  border-radius: 4px;
  box-shadow: 0 0 0 1px rgb(255 255 255 / 6%);
}
</style>

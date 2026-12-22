<script setup lang="ts">
// The app's icons, drawn on one 16 px grid. Always decorative: the control
// around it carries the name.
const PATHS = {
  plus: 'M8 3v10M3 8h10',
  close: 'M4 4l8 8M12 4l-8 8',
  check: 'M3 8.5l3.2 3.2L13 4.8',
  more: 'M3.5 8h.01M8 8h.01M12.5 8h.01',
  refresh: 'M13 8a5 5 0 1 1-1.5-3.55M13 2.5v3h-3',
  play: 'M5 3.2v9.6L12.5 8z',
  pause: 'M5.5 3.5v9M10.5 3.5v9',
  settings: 'M2 5h6.3M12.7 5H14M2 11h1.3M7.7 11H14M10.5 7.2a2.2 2.2 0 1 0 0-4.4 2.2 2.2 0 0 0 0 4.4zM5.5 13.2a2.2 2.2 0 1 0 0-4.4 2.2 2.2 0 0 0 0 4.4z',
  edit: 'M3 13l.6-2.6 7-7 2 2-7 7z',
  chevron: 'M4 6l4 4 4-4',
} as const
defineProps<{ name: keyof typeof PATHS }>()
</script>

<template>
  <svg class="icon" :data-name="name" viewBox="0 0 16 16" aria-hidden="true">
    <path :d="PATHS[name]" />
  </svg>
</template>

<style scoped>
.icon {
  width: 16px;
  height: 16px;
  flex: none;
  fill: none;
  stroke: currentColor;
  stroke-width: 1.5;
  stroke-linecap: round;
  stroke-linejoin: round;
}
.icon[data-name='more'],
.icon[data-name='pause'] {
  stroke-width: 2.2;
}
.icon[data-name='play'] {
  fill: currentColor;
}
</style>

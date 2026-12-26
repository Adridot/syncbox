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
  forward: 'M2 8h12M9 3l5 5-5 5',
  folder: 'M2 4a1 1 0 0 1 1-1h3l2 2h5a1 1 0 0 1 1 1v6a1 1 0 0 1-1 1H3a1 1 0 0 1-1-1zM2 7h12',
  minus: 'M4 8h8',
  events: 'M3 4h10v9.5H3zM3 7h10M5.5 2.5V5M10.5 2.5V5',
  performances: 'M2.6 5.7A5.7 5.7 0 1 1 2.4 9M2.4 2.8v3h3M8 5v3.2l2.1 1.3',
  library: 'M3 3v10M6 3v10M9 3v10M11.4 3.3l2.2 9.6',
  collection:
    'M8 14A6 6 0 1 0 8 2a6 6 0 0 0 0 12zM8 9.5a1.5 1.5 0 1 0 0-3 1.5 1.5 0 0 0 0 3z',
  versions: 'M8 2.5l6 3-6 3-6-3zM2.4 8.4L8 11.2l5.6-2.8M2.4 11L8 13.8l5.6-2.8',
  download: 'M8 2.5v7M5 6.7l3 3 3-3M3 10.5v3h10v-3',
  waiting: 'M8 14A6 6 0 1 0 8 2a6 6 0 0 0 0 12zM8 4.8V8l2.2 1.4',
  alert: 'M8 14A6 6 0 1 0 8 2a6 6 0 0 0 0 12zM8 5v3.4M8 11h.01',
  ready: 'M8 14A6 6 0 1 0 8 2a6 6 0 0 0 0 12zM5.4 8.2l1.8 1.8 3.4-3.7',
  review: 'M2.2 4.6l1.1 1.1 2-2.2M2.2 10.8l1.1 1.1 2-2.2M8 4.8h6M8 11h6',
  link: 'M6.8 5H5a3 3 0 0 0 0 6h1.8M9.2 5H11a3 3 0 0 1 0 6H9.2M5.8 8h4.4',
  search: 'M7 12A5 5 0 1 0 7 2a5 5 0 0 0 0 10zM10.7 10.7L14 14',
  pin: 'M8 10v4M5.4 2.3h5.2M6.3 2.3v3.8L4 8.4V10h8V8.4L9.7 6.1V2.3',
  star: 'M8 2.2l1.8 3.7 4 .6-2.9 2.8.7 4L8 11.4l-3.6 1.9.7-4L2.2 6.5l4-.6z',
  note: 'M6.2 11.8V3.6l6.6-1.4v8M6.2 11.8a1.9 1.9 0 1 1-3.8 0 1.9 1.9 0 0 1 3.8 0zM12.8 10.2a1.9 1.9 0 1 1-3.8 0 1.9 1.9 0 0 1 3.8 0z',
} as const
export type IconName = keyof typeof PATHS
defineProps<{ name: IconName }>()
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

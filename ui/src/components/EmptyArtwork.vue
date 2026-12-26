<script setup lang="ts">
// Local illustrations for the places that have no music to show yet.
defineProps<{ place: 'events' | 'performances' | 'library' | 'collection' }>()
</script>

<template>
  <svg class="artwork" viewBox="0 0 184 96" width="184" height="96" aria-hidden="true">
    <g v-if="place === 'events'">
      <rect x="4" y="12" width="176" height="72" rx="6" fill="var(--bg-raised)" stroke="var(--line-strong)" />
      <g v-for="(tone, i) of ['var(--play)', 'var(--cue)']" :key="tone" :transform="`translate(${37 + i * 110} 44)`">
        <circle r="24" fill="var(--bg-well)" stroke="var(--line-strong)" />
        <path d="M-19 0a19 19 0 0 1 19-19 M19 0A19 19 0 0 1 0 19" fill="none" stroke="var(--bg-high)" stroke-width="5" />
        <circle r="9" :fill="tone" />
        <circle r="2" fill="var(--bg-well)" />
        <path d="M-22 30h8m3 0h8m3 0h8m3 0h8" :stroke="tone" stroke-width="4" />
        <path d="M1-23v5" :stroke="tone" stroke-width="2" />
      </g>
      <path d="M70 13v70m44-70v70" stroke="var(--line-strong)" />
      <path d="M82 34v26m20-26v26M79 72h26" stroke="var(--bg-well)" stroke-width="4" />
      <path d="M77 40h10m10 11h10M91 67v10" stroke="var(--text-soft)" stroke-width="3" />
      <circle cx="82" cy="24" r="3" fill="var(--play)" />
      <circle cx="102" cy="24" r="3" fill="var(--cue)" />
    </g>
    <g v-else-if="place === 'performances'">
      <path d="M4 13h176M4 83h176" stroke="var(--line-strong)" stroke-dasharray="1 7" stroke-width="5" />
      <path d="M4 48h176" stroke="var(--line)" />
      <path
        d="M6 45v6m6-11v16m6-22v28m6-38v48m6-41v34m6-23v12m6-17v22m6-28v34m6-39v44m6-50v56m6-42v28m6-22v16m6-12v8m6-14v20m6-25v30m6-22v14m6-20v26"
        stroke="var(--play)" stroke-width="3" stroke-linecap="round"
      />
      <path
        d="M114 25v46m6-38v30m6-23v16m6-12v8m6-14v20m6-30v40m6-34v28m6-22v16m6-20v24m6-18v12m6-9v6"
        stroke="var(--line-strong)" stroke-width="3" stroke-linecap="round"
      />
      <path d="M108 13v70" stroke="var(--cue)" stroke-width="2" />
      <path d="M102 10h12l-6 10z" fill="var(--cue)" />
    </g>
    <g v-else-if="place === 'library'">
      <g transform="translate(137 48)">
        <circle r="36" fill="var(--bg-well)" stroke="var(--line-strong)" />
        <circle v-for="r of [21, 25, 29, 33]" :key="r" :r="r" fill="none" stroke="var(--line)" />
        <circle r="13" fill="var(--cue)" />
        <circle r="3" fill="var(--bg-well)" />
      </g>
      <g transform="rotate(-10 52 50)">
        <rect x="18" y="14" width="70" height="70" rx="3" fill="#453668" />
        <path d="M18 45 49 14h12L18 57zm0 24 55-55h12L18 81z" fill="#d2adf8" />
      </g>
      <rect x="52" y="10" width="76" height="76" rx="3" fill="#244957" />
      <circle cx="95" cy="44" r="23" fill="var(--play)" />
      <path d="m52 61 24-18 52 27v16H52Z" fill="#132730" />
      <path d="m52 79 76-25v13L64 86H52Z" fill="var(--play)" />
    </g>
    <g v-else transform="translate(88 47)">
      <circle r="39" fill="var(--bg-well)" stroke="var(--line-strong)" />
      <circle v-for="r of [20, 24, 28, 32, 36]" :key="r" :r="r" fill="none" stroke="var(--bg-high)" />
      <circle r="14" fill="var(--cue)" />
      <circle r="3" fill="var(--bg-base)" />
      <circle cx="30" cy="22" r="18" fill="var(--play)" stroke="var(--bg-base)" stroke-width="3" />
      <path d="m23 22 5 5 9-10" fill="none" stroke="var(--play-ink)" stroke-width="3" stroke-linecap="round" />
    </g>
  </svg>
</template>

<style scoped>
.artwork {
  display: block;
  margin: 0 auto 18px;
}
</style>

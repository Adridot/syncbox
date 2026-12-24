<script setup lang="ts">
// What replacing a whole database changes, in numbers the user can recognize.
// A number the engine could not read is left out rather than shown as zero.
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

import type { Holdings } from '../api/types'

const props = defineProps<{ now: Holdings; then: Holdings }>()
const { t } = useI18n()

const KINDS = ['tracks', 'playlists', 'events', 'sources', 'performances'] as const
const rows = computed(() =>
  KINDS.flatMap((kind) => {
    const [now, then] = [props.now[kind], props.then[kind]]
    return now === undefined || then === undefined ? [] : [{ kind, now, then }]
  }),
)
</script>

<template>
  <table>
    <thead>
      <tr>
        <td />
        <th scope="col">{{ t('settings.now') }}</th>
        <th scope="col">{{ t('settings.then') }}</th>
      </tr>
    </thead>
    <tbody>
      <tr v-for="{ kind, now, then } in rows" :key="kind">
        <th scope="row">{{ t(`settings.count.${kind}`) }}</th>
        <td>{{ now }}</td>
        <td :class="{ cue: now !== then }">{{ then }}</td>
      </tr>
    </tbody>
  </table>
</template>

<style scoped>
table {
  width: 100%;
  border-collapse: collapse;
  font-variant-numeric: tabular-nums;
}
th {
  font-weight: 400;
  color: var(--text-soft);
}
td,
th {
  padding: 6px 0;
  text-align: right;
}
th[scope='row'] {
  text-align: left;
}
tbody tr {
  border-top: 1px solid var(--line);
}
</style>

<script setup lang="ts">
// The state of a track as a light, first thing on its row: a green tick in
// Rekordbox, orange when it waits for you. The name of the state goes with it.
import { computed } from 'vue'

import type { AcquisitionState } from '../lib/acquisition'
import { stateLabel, toneOf } from '../lib/tracks'
import Icon from './Icon.vue'

const props = defineProps<{ status: string; download?: AcquisitionState }>()
const tone = computed(() => toneOf(props.status, props.download))
const label = computed(() => stateLabel(props.status, props.download))
</script>

<template>
  <span class="light" role="img" :data-tone="tone" :aria-label="label" :title="label">
    <Icon v-if="tone === 'done'" name="check" />
    <i v-else />
  </span>
</template>

<style scoped>
.light {
  display: flex;
  justify-content: center;
  width: 16px;
  color: var(--play);
}
i {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--text);
}
[data-tone='todo'] i,
[data-tone='busy'] i {
  background: var(--cue);
}
[data-tone='busy'] i {
  animation: cue 0.9s steps(2, jump-none) infinite;
}
[data-tone='off'] i {
  background: var(--line-strong);
}
</style>

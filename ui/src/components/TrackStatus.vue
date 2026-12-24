<script setup lang="ts">
// The state of a row in an event or in the library: an icon, and the word for
// it. What is applied keeps its tick only, so that the exceptions are what one sees.
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

import type { AcquisitionState } from '../lib/acquisition'
import { LOOKS, type Work } from '../lib/eventWork'
import { stateLabel } from '../lib/tracks'
import Icon from './Icon.vue'

const props = defineProps<{
  work: Work
  status: string
  download?: AcquisitionState
  /** who the track can be downloaded from */
  provider?: string
}>()
const { t } = useI18n()

const label = computed(() => {
  if (props.work === 'busy') return stateLabel(props.status, props.download)
  if (props.work === 'unchecked') return t(props.status === 'missing_link' ? 'track.missing_link' : 'track.tags_unchecked')
  if (props.work === 'get' && props.provider === 'deezer') return t('work.getDeezer')
  // Deezer's fallback quality: worth knowing before playing it on a big system
  if (props.work === 'ready' && props.download?.quality === 0) return t('track.low_quality')
  return t(`work.${props.work}`)
})
</script>

<template>
  <span class="status" :class="LOOKS[work][1]" :title="label">
    <Icon :name="LOOKS[work][0]" />
    <span :class="work === 'applied' ? 'sr-only' : 'cut'">{{ label }}</span>
  </span>
</template>

<style scoped>
.status {
  position: relative;
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 6px;
  min-width: 0;
}
</style>

<script setup lang="ts">
// The outcome of the last action, shown where it was made.
import { watch } from 'vue'
import { useI18n } from 'vue-i18n'

import { announce } from '../lib/announce'
import Icon from './Icon.vue'

export interface Notice {
  /** info: something to know, that nobody did wrong */
  tone: 'success' | 'info' | 'error'
  text: string
}
const props = defineProps<{ notice: Notice | null }>()
const emit = defineEmits<{ close: [] }>()
const { t } = useI18n()
watch(
  () => props.notice,
  (notice) => notice && notice.tone !== 'error' && void announce(notice.text),
  { immediate: true },
)
</script>

<template>
  <div v-if="notice" class="notice" :data-tone="notice.tone" :role="notice.tone === 'error' ? 'alert' : undefined">
    <span class="text">{{ notice.text }}</span>
    <slot />
    <button class="btn-icon" :aria-label="t('common.close')" @click="emit('close')">
      <Icon name="close" />
    </button>
  </div>
</template>

<style scoped>
.notice {
  display: flex;
  align-items: center;
  gap: 8px;
  margin: 0 20px 10px;
  padding: 3px 4px 3px 12px;
  border-left: 3px solid var(--play);
  background: var(--bg-raised);
}
.notice[data-tone='info'] {
  border-color: var(--cue);
}
.notice[data-tone='error'] {
  border-color: var(--stop);
}
.text {
  flex: 1;
  -webkit-user-select: text;
  user-select: text;
}
</style>

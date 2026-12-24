<script setup lang="ts">
// A reviewed plan that cannot be sent any more: why, what is different, and the
// button to look again. How each write finds out stays with its own dialog.
import { useI18n } from 'vue-i18n'

defineProps<{
  message: string
  /** n: its place in the list; none when it left it */
  differences: Array<{ key: string | number; n?: number | null; name: string; why: string }>
  /** the outcome is unknown: there is no new plan yet, only a check to run */
  lost: boolean
  busy: boolean
}>()
const emit = defineEmits<{ again: [] }>()
const { t } = useI18n()
const SHOWN = 25
</script>

<template>
  <div class="refused">
    <p class="cue" role="alert">{{ message }}</p>
    <slot />
    <ul v-if="differences.length" :aria-label="t('plan.differences')">
      <li v-for="{ key, n, name, why } of differences.slice(0, SHOWN)" :key="key">
        <span class="dim">{{ n && `#${n}` }}</span>
        <span>{{ name }}</span>
        <span class="cue">{{ why }}</span>
      </li>
    </ul>
    <p v-if="differences.length > SHOWN">{{ t('plan.moreDifferences', differences.length - SHOWN) }}</p>
    <!-- here, not in the foot: a double click must never land on the button
         that writes -->
    <button class="btn-secondary" :disabled="busy" @click="emit('again')">
      {{ t(lost ? 'recovery.check' : 'plan.refresh') }}
    </button>
  </div>
</template>

<style scoped>
.refused {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 14px;
}
ul {
  align-self: stretch;
  margin: 0;
  padding: 0;
  border-top: 1px solid var(--line);
  list-style: none;
}
li {
  display: flex;
  align-items: baseline;
  gap: 12px;
  padding: 7px 0;
  border-bottom: 1px solid var(--line);
}
li > :nth-child(2) {
  flex: 1;
  min-width: 0;
  color: var(--text);
  overflow-wrap: anywhere;
}
</style>

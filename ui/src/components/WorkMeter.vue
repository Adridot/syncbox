<script setup lang="ts">
// How far a list is, and what each of its tracks waits for: every figure is
// the filter that shows its rows.
import { useI18n } from 'vue-i18n'

import { LOOKS, WORKS, type Work, type WorkFilter } from '../lib/eventWork'
import Icon from './Icon.vue'

const props = defineProps<{
  tally: Partial<Record<Work, number>>
  /** how many tracks the list holds */
  size: number
  /** how many the last reading of the playlist moved */
  changes?: number
}>()
const filter = defineModel<WorkFilter>({ required: true })
const { t } = useI18n()

const numberOf = (work: Work) => props.tally[work] ?? 0
const toggle = (one: WorkFilter) => (filter.value = filter.value === one ? 'all' : one)
</script>

<template>
  <div class="meter" role="group" :aria-label="t('work.label')">
    <button
      v-if="size"
      class="filter figures dim"
      :disabled="!numberOf('applied')"
      :aria-pressed="filter === 'applied'"
      @click="toggle('applied')"
    >
      <span class="progress" aria-hidden="true">
        <span :style="{ width: `${100 * numberOf('applied') / size}%` }" />
      </span>
      <b>{{ numberOf('applied') }}</b> / {{ t('events.appliedOf', size) }}
    </button>
    <template v-for="work in WORKS" :key="work">
      <button
        v-if="numberOf(work)"
        class="filter"
        :class="LOOKS[work][1]"
        :aria-pressed="filter === work"
        @click="toggle(work)"
      >
        <Icon :name="LOOKS[work][0]" />{{ t(`work.count.${work}`, numberOf(work)) }}
      </button>
    </template>
    <button v-if="changes" class="filter play" :aria-pressed="filter === 'changes'" @click="toggle('changes')">
      <Icon name="refresh" />{{ t('work.count.changes', changes) }}
    </button>
    <button v-if="filter !== 'all'" class="filter" @click="filter = 'all'">
      <Icon name="close" />{{ t('work.all') }}
    </button>
    <slot />
  </div>
</template>

<style scoped>
.meter {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 2px 6px;
  min-height: 28px;
  padding: 0 20px 8px;
}
.figures {
  margin-left: -6px;
  padding: 0 6px;
  gap: 4px;
}
.figures:disabled {
  opacity: 1;
}
.progress {
  width: 68px;
  margin-right: 5px;
  border-radius: 2px;
  overflow: hidden;
  background: var(--line-strong);
}
.progress span {
  display: block;
  height: 4px;
  background: var(--play);
}
.figures b {
  color: var(--text);
  font-weight: 600;
}
/* the colour is the one of the rows it shows */
.filter.cue {
  color: var(--cue);
}
.filter.fetch {
  color: var(--fetch);
}
.filter.stop {
  color: var(--stop);
}
.filter.play {
  color: var(--play);
}
</style>

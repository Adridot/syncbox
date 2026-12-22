<script setup lang="ts">
// The groups of a list as filters: only those that hold something show up.
import { computed, watch } from 'vue'
import { useI18n } from 'vue-i18n'

import { type Counts, GROUPS, type GroupFilter, sizeOf } from '../lib/groups'

const props = defineProps<{ counts: Counts }>()
const filter = defineModel<GroupFilter>({ required: true })
const { t } = useI18n()

const shown = computed<Array<[GroupFilter, number]>>(() => [
  ['all', sizeOf(props.counts)],
  ...GROUPS.filter((group) => props.counts[group]).map((group): [GroupFilter, number] => [
    group,
    props.counts[group],
  ]),
])
// the last track of a group was dealt with: back to the whole list
watch(shown, (list) => {
  if (!list.some(([name]) => name === filter.value)) filter.value = 'all'
})
</script>

<template>
  <div class="filters" role="group" :aria-label="t('group.label')">
    <button
      v-for="[name, n] in shown"
      :key="name"
      class="filter"
      :aria-pressed="filter === name"
      @click="filter = name"
    >
      {{ t(`group.${name}`) }} <span class="n">{{ n }}</span>
    </button>
    <span class="spacer" />
    <slot />
  </div>
</template>

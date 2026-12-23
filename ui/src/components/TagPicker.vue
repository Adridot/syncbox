<script setup lang="ts">
// Rekordbox tags, picked among those that exist: Syncbox never creates one for
// a followed playlist, so there is nothing to type and nothing to misspell.
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

import type { MyTag } from '../api/types'
import Icon from './Icon.vue'

const props = defineProps<{ catalog: MyTag[]; label: string; suggestion?: string; disabled?: boolean }>()
const tags = defineModel<string[]>({ required: true })
const { t } = useI18n()

const byCategory = computed(() => {
  const groups = new Map<string, string[]>()
  for (const { name, category } of props.catalog)
    if (!tags.value.includes(name))
      groups.set(category ?? '', [...(groups.get(category ?? '') ?? []), name])
  return [...groups]
})
const add = (name: string) => (tags.value = [...tags.value, name])
function onSelect(event: Event) {
  const select = event.target as HTMLSelectElement
  if (select.value) add(select.value)
  select.value = ''
}
</script>

<template>
  <span class="tags">
    <span v-for="tag in tags" :key="tag" class="tag">
      {{ tag }}
      <button
        type="button"
        :disabled="disabled"
        :aria-label="t('tags.remove', { tag })"
        @click="tags = tags.filter((other) => other !== tag)"
      >
        <Icon name="close" />
      </button>
    </span>
    <button
      v-if="suggestion && !tags.includes(suggestion)"
      type="button"
      class="btn-secondary"
      :disabled="disabled"
      @click="add(suggestion)"
    >
      <Icon name="plus" />{{ suggestion }}
    </button>
    <select :aria-label="label" :disabled="disabled" @change="onSelect">
      <option value="">{{ label }}</option>
      <optgroup v-for="[category, names] in byCategory" :key="category" :label="category">
        <option v-for="name in names" :key="name">{{ name }}</option>
      </optgroup>
    </select>
  </span>
</template>

<style scoped>
.tags {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}
.tag {
  display: inline-flex;
  align-items: center;
  min-height: var(--control);
  padding-left: 10px;
  border-radius: var(--radius);
  background: var(--bg-high);
  color: var(--text);
}
.tag button {
  display: flex;
  align-items: center;
  height: var(--control);
  padding: 0 7px;
  border: 0;
  background: none;
  color: var(--text-soft);
  cursor: pointer;
}
.tag button:hover {
  color: var(--text);
}
select {
  max-width: 200px;
}
</style>

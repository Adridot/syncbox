<script setup lang="ts" generic="Row extends { id: number | string }">
// The tracks of a plan, a page at a time: each one can be read before the
// button that writes.
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'

const props = defineProps<{ rows: Row[] }>()
defineSlots<{ default(props: { row: Row }): unknown }>()
const { t } = useI18n()

const SIZE = 25
const start = ref(0)
const end = computed(() => Math.min(props.rows.length, start.value + SIZE))
watch(
  () => props.rows,
  () => (start.value = 0),
)
</script>

<template>
  <ul>
    <li v-for="row of rows.slice(start, end)" :key="row.id"><slot :row="row" /></li>
  </ul>
  <div v-if="rows.length > SIZE" class="pages">
    <button class="btn-quiet" :disabled="!start" @click="start -= SIZE">{{ t('apply.previous') }}</button>
    <span role="status">{{ start + 1 }}–{{ end }} / {{ rows.length }}</span>
    <button class="btn-quiet" :disabled="end === rows.length" @click="start += SIZE">{{ t('apply.next') }}</button>
  </div>
</template>

<style scoped>
.pages,
li {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
}
ul {
  margin: 0;
  padding: 0;
  border-top: 1px solid var(--line);
  list-style: none;
}
li {
  padding: 7px 0;
  border-bottom: 1px solid var(--line);
}
li > :slotted(.what) {
  flex: 1;
  min-width: 0;
  color: var(--text);
  overflow-wrap: anywhere;
}
li :slotted(.effect) {
  display: block;
}
</style>

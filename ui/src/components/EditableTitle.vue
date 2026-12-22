<script setup lang="ts">
// A title changed in place: Enter or leaving the field saves, Escape gives up.
import { type VNode, ref } from 'vue'

import Icon from './Icon.vue'

const props = defineProps<{
  title: string
  /** what is edited, when the title shown is only a stand-in for it */
  value?: string
  label: string
  locked?: boolean
}>()
const emit = defineEmits<{ rename: [name: string] }>()
const draft = ref<string | null>(null)

const current = () => props.value ?? props.title
function save() {
  const name = draft.value?.trim()
  draft.value = null
  if (name !== undefined && name !== current()) emit('rename', name)
}
function focus({ el }: VNode) {
  ;(el as HTMLInputElement).focus()
  ;(el as HTMLInputElement).select()
}
</script>

<template>
  <form v-if="draft !== null" @submit.prevent="save">
    <input
      v-model="draft"
      :aria-label="label"
      autocomplete="off"
      @vue:mounted="focus"
      @blur="save"
      @keydown.esc="draft = null"
    />
  </form>
  <h1 v-else>
    <span class="cut">{{ title }}</span>
    <button v-if="!locked" class="btn-icon" :aria-label="label" :title="label" @click="draft = current()">
      <Icon name="edit" />
    </button>
  </h1>
</template>

<style scoped>
h1 {
  display: flex;
  align-items: center;
  gap: 2px;
}
input {
  width: 100%;
  min-height: 30px;
  font-size: var(--size-title);
  font-weight: 600;
}
</style>

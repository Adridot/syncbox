<script setup lang="ts">
// One drop-down for every "more actions". The browser's own popover does the
// hard part: top layer (never clipped by a scrolling table), closing on Escape
// or an outside click, focus back on the button. Only the position is ours.
import { ref, useId } from 'vue'

import Icon from './Icon.vue'

/** `text`: the label is written on the button, not only read out */
defineProps<{ label: string; text?: boolean }>()
const id = useId()
const button = ref<HTMLElement | null>(null)
const menu = ref<HTMLElement | null>(null)

const items = () => [...(menu.value?.querySelectorAll<HTMLElement>('button:not(:disabled)') ?? [])]

function place(event: Event) {
  if ((event as ToggleEvent).newState !== 'open' || !button.value || !menu.value) return
  const box = button.value.getBoundingClientRect()
  const below = box.bottom < window.innerHeight * 0.6
  Object.assign(menu.value.style, {
    left: 'auto',
    right: `${Math.max(8, window.innerWidth - box.right)}px`,
    top: below ? `${box.bottom + 4}px` : 'auto',
    bottom: below ? 'auto' : `${window.innerHeight - box.top + 4}px`,
  })
}
function onToggle(event: Event) {
  if ((event as ToggleEvent).newState !== 'open' || !menu.value) return
  // Only an open popover has a measurable width. The sidebar can be narrower.
  if (menu.value.getBoundingClientRect().left < 8) {
    menu.value.style.right = 'auto'
    menu.value.style.left = '8px'
  }
  items()[0]?.focus()
}
function move(event: KeyboardEvent, step: number) {
  event.preventDefault()
  const list = items()
  const at = list.indexOf(document.activeElement as HTMLElement)
  list[(at + step + list.length) % list.length]?.focus()
}
</script>

<template>
  <button
    ref="button"
    type="button"
    :class="text ? 'btn-secondary' : 'btn-icon'"
    :popovertarget="id"
    :aria-label="text ? undefined : label"
    :title="text ? undefined : label"
    aria-haspopup="menu"
  >
    <template v-if="text">{{ label }}</template>
    <Icon :name="text ? 'chevron' : 'more'" />
  </button>
  <div
    :id="id"
    ref="menu"
    popover
    role="menu"
    class="menu"
    @beforetoggle="place"
    @toggle="onToggle"
    @click="menu?.hidePopover?.()"
    @keydown.down="move($event, 1)"
    @keydown.up="move($event, -1)"
  >
    <slot />
  </div>
</template>

<style scoped>
.menu {
  position: fixed;
  inset: auto;
  margin: 0;
  width: max-content;
  min-width: 190px;
  max-width: 340px;
  padding: 5px;
  border: 1px solid var(--line-strong);
  border-radius: 8px;
  background: var(--bg-raised);
  color: var(--text);
  box-shadow: var(--shadow);
}
.menu :slotted(button) {
  display: block;
  width: 100%;
  min-height: var(--control);
  padding: 4px 10px;
  border: 0;
  border-radius: 5px;
  background: none;
  text-align: left;
  cursor: pointer;
}
.menu :slotted(button:hover),
.menu :slotted(button:focus-visible) {
  background: var(--bg-high);
  outline: none;
}
.menu :slotted(button.danger) {
  color: var(--stop);
}
.menu :slotted(hr) {
  margin: 5px 4px;
  border: 0;
  border-top: 1px solid var(--line-strong);
}
</style>

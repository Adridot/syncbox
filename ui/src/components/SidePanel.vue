<script setup lang="ts">
// What one looks at beside the list, without leaving it: nothing is covered,
// the list stays usable. Only one is open at a time; Escape closes it.
import { onActivated, onBeforeUnmount, onDeactivated, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'

import Icon from './Icon.vue'

/** busy: as in ModalShell, a write is on its way: it stays to tell how it ended */
const props = defineProps<{ title: string; busy?: boolean }>()
const emit = defineEmits<{ close: [] }>()
const close = () => props.busy || emit('close')
const { t } = useI18n()

/* In a small window the list steps aside (base.css). Said by a class: WebKit
   does not always look at a :has() again once the panel is gone. */
const panel = ref<HTMLElement | null>(null)
let split: Element | null | undefined
const makeRoom = () => {
  split = panel.value?.closest('.split')
  split?.classList.add('with-panel')
}
const giveBack = () => split?.classList.remove('with-panel')
onMounted(makeRoom)
onBeforeUnmount(giveBack)
// a check of the collection can be left with its panel open
onActivated(makeRoom)
onDeactivated(giveBack)

function onEscape(event: KeyboardEvent) {
  // a menu opened from here closes first
  if (!(event.target as Element).closest('[popover]')) close()
}
</script>

<template>
  <aside ref="panel" class="side-panel" tabindex="-1" :aria-label="title" @keydown.esc.stop="onEscape">
    <header>
      <span class="cut">{{ title }}</span>
      <button
        class="btn-icon"
        :aria-label="t('common.closePanel')"
        :title="t('common.closePanel')"
        :disabled="busy"
        @click="close"
      >
        <Icon name="close" />
      </button>
    </header>
    <div v-if="$slots.context" class="context"><slot name="context" /></div>
    <!-- table-body: a long list inside only draws the rows in view -->
    <div class="content table-body"><slot /></div>
    <footer v-if="$slots.foot"><slot name="foot" /></footer>
  </aside>
</template>

<style scoped>
.side-panel {
  display: flex;
  flex-direction: column;
  flex: none;
  width: clamp(314px, 33vw, 380px);
  min-height: 0;
  border-left: 1px solid var(--line);
  background: var(--bg-raised);
  overflow-wrap: anywhere;
}
.side-panel:focus-visible {
  outline-offset: -2px;
}
header {
  flex: none;
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 12px 10px 12px 18px;
  border-bottom: 1px solid var(--line);
  font-size: var(--size-large);
  font-weight: 600;
}
.context {
  flex: none;
  max-height: 24vh;
  overflow-y: auto;
  padding: 14px 18px;
  border-bottom: 1px solid var(--line);
}
.content {
  flex: 1;
  display: flex;
  flex-direction: column;
  gap: 14px;
  min-height: 0;
  padding: 16px 18px;
  overflow-y: auto;
  overscroll-behavior: contain;
}
.context + .content {
  padding-top: 0;
}
.content > :slotted(*) {
  flex: none;
}
footer {
  flex: none;
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 14px 18px 16px;
  border-top: 1px solid var(--line);
}
footer :slotted(.btn-primary),
footer :slotted(.btn-secondary) {
  min-height: 36px;
  white-space: normal;
}
</style>

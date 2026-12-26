<script setup lang="ts">
// The one dialog frame: title, a body that scrolls, buttons that stay in view.
// Focus moves in on opening, Tab cycles inside, and goes back to the opener.
import { onBeforeUnmount, onMounted, onUpdated, ref, useId } from 'vue'

/** busy: the request is on its way, the dialog stays to tell how it ended */
const props = defineProps<{ title: string; width?: string; busy?: boolean }>()
const emit = defineEmits<{ close: [] }>()
const close = () => props.busy || emit('close')

const titleId = useId()
const modal = ref<HTMLElement | null>(null)
let opener: HTMLElement | null = null

function focusables(): HTMLElement[] {
  return [
    ...(modal.value?.querySelectorAll<HTMLElement>(
      'button, [href], input, select, textarea, summary, [tabindex]:not([tabindex="-1"])',
    ) ?? []),
  ].filter((el) => !el.hasAttribute('disabled') && !el.closest('[popover]'))
}

function onKeydown(event: KeyboardEvent) {
  const active = document.activeElement as HTMLElement | null
  // another dialog (a consent) or a menu is on top of this one: its turn
  if (!modal.value?.contains(active) && active?.closest('[aria-modal], [popover]')) return
  if (event.key === 'Escape') {
    if (!active?.closest('[popover]')) close()
    return
  }
  if (event.key !== 'Tab') return
  const items = focusables()
  if (!items.length) {
    // every button waits for the engine: nowhere to go, and not to the page behind
    event.preventDefault()
    modal.value?.focus()
    return
  }
  const first = items[0]
  const last = items[items.length - 1]
  // nowhere: the button that had the keyboard was disabled
  const lost = !modal.value?.contains(active)
  if (event.shiftKey && (lost || active === first || active === modal.value)) {
    event.preventDefault()
    last.focus()
  } else if (!event.shiftKey && (lost || active === last)) {
    event.preventDefault()
    first.focus()
  }
}

onMounted(() => {
  opener = document.activeElement as HTMLElement | null
  document.addEventListener('keydown', onKeydown)
  // the first field if there is one; never a button that would act on Enter
  const field = modal.value?.querySelector<HTMLElement>('[autofocus], input:not([type="checkbox"])')
  ;(field ?? modal.value)?.focus()
})
// what had the keyboard was replaced: it stays in the dialog, and never goes on
// to the page behind
onUpdated(() => {
  if (document.activeElement === document.body) modal.value?.focus({ preventScroll: true })
})
onBeforeUnmount(() => {
  document.removeEventListener('keydown', onKeydown)
  opener?.focus()
})
</script>

<template>
  <Teleport to="body">
    <div class="backdrop" @mousedown.self="close">
      <div
        ref="modal"
        class="modal"
        role="dialog"
        aria-modal="true"
        :aria-labelledby="titleId"
        tabindex="-1"
        :style="{ maxWidth: width ?? '520px' }"
      >
        <h2 :id="titleId">{{ title }}</h2>
        <div v-if="$slots.context" class="context"><slot name="context" /></div>
        <div class="modal-body"><slot /></div>
        <div v-if="$slots.foot" class="modal-foot"><slot name="foot" /></div>
      </div>
    </div>
  </Teleport>
</template>

<style scoped>
.backdrop {
  position: fixed;
  inset: 0;
  z-index: 60;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px;
  background: rgb(0 0 0 / 0.55);
}
.modal {
  display: flex;
  flex-direction: column;
  width: 100%;
  max-height: calc(100vh - 48px);
  border: 1px solid var(--line-strong);
  border-radius: var(--radius-modal);
  background: var(--bg-raised);
  box-shadow: var(--shadow);
  outline: none;
}
h2 {
  flex: none;
  max-height: 25vh;
  overflow-y: auto;
  overflow-wrap: anywhere;
  padding: 18px 22px 12px;
  font-size: 18px;
  letter-spacing: -0.02em;
}
.context {
  flex: none;
  max-height: 24vh;
  overflow-y: auto;
  padding: 4px 22px 14px;
  border-bottom: 1px solid var(--line);
}
.modal-body {
  display: flex;
  flex-direction: column;
  gap: 14px;
  min-height: 0;
  overflow-y: auto;
  overscroll-behavior: contain;
  scroll-padding-block: 8px;
  padding: 4px 22px 18px;
  overflow-wrap: anywhere;
  color: var(--text-soft);
}
.modal-body > :slotted(*) {
  flex-shrink: 0;
}
.modal-foot {
  display: flex;
  flex: none;
  flex-wrap: wrap;
  border-top: 1px solid var(--line);
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
  padding: 14px 22px;
}
.modal-foot > :slotted(button) {
  min-height: 32px;
  max-width: 100%;
  white-space: normal;
  overflow-wrap: anywhere;
}
.modal-foot > :slotted(.left) {
  margin-right: auto;
}
</style>

<script setup lang="ts">
// The engine stopped and could not be restarted: nothing below can work.
import { nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'

import { hasShell, restartSidecar, revealLog } from '../shell'
import { useStatusStore } from '../stores/status'

const { t } = useI18n()
const status = useStatusStore()
const restarting = ref(false)
const button = ref<HTMLButtonElement | null>(null)
let gone = false
let opener: Element | null = null
onMounted(() => {
  opener = document.activeElement
  // an open dialog is above, and keeps the keyboard
  if (!document.querySelector('[aria-modal="true"]')) button.value?.focus()
})
onBeforeUnmount(() => {
  gone = true
  void nextTick(() => {
    // the screen is no longer inert; an open dialog has kept its own focus
    if (document.activeElement === document.body) (opener as HTMLElement | null)?.focus?.()
  })
})

async function restart() {
  restarting.value = true
  await restartSidecar()
  for (let attempt = 0; attempt < 20 && !gone && status.backendDown; attempt++) {
    await new Promise((resolve) => setTimeout(resolve, 500))
    await status.refresh()
  }
  restarting.value = false
}
</script>

<template>
  <div class="down" role="alertdialog" :aria-label="t('backendDown.title')">
    <div class="empty">
      <h2>{{ t('backendDown.title') }}</h2>
      <p>
        {{ t(`backendDown.${status.backendDownReason === 'port_collision' ? 'port' : 'body'}`) }}
      </p>
      <button ref="button" class="btn-primary" :disabled="restarting" @click="restart">
        {{ t(restarting ? 'backendDown.restarting' : 'backendDown.restart') }}
      </button>
      <button v-if="hasShell()" class="btn-secondary" @click="revealLog">{{ t('backendDown.log') }}</button>
    </div>
  </div>
</template>

<style scoped>
.down {
  position: absolute;
  inset: 0;
  z-index: 40;
  background: var(--bg-base);
}
</style>

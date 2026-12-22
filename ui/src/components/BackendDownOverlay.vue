<script setup lang="ts">
// The engine stopped and could not be restarted: nothing below can work.
import { onBeforeUnmount, ref } from 'vue'
import { useI18n } from 'vue-i18n'

import { restartSidecar } from '../shell'
import { useStatusStore } from '../stores/status'

const { t } = useI18n()
const status = useStatusStore()
const restarting = ref(false)
let gone = false
onBeforeUnmount(() => (gone = true))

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
      <button class="btn-primary" :disabled="restarting" @click="restart">
        {{ t(restarting ? 'backendDown.restarting' : 'backendDown.restart') }}
      </button>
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

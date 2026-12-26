<script setup lang="ts">
// The frame of a check: what it looks for, or the one sentence that says all
// is well. `count` is null until the list is there.
import { useI18n } from 'vue-i18n'

import EmptyArtwork from '../../components/EmptyArtwork.vue'
import NoticeBar from '../../components/NoticeBar.vue'
import type { Check } from '../../lib/check'
import type { CollectionCheck } from '../../router'

const props = defineProps<{ name: CollectionCheck; check: Check; count: number | null }>()
const { t } = useI18n()
const close = () => (props.check.notice = null)
</script>

<template>
  <div class="check-frame">
    <section class="split-detail" tabindex="-1" :aria-label="t(`collection.${name}.title`)">
      <header class="detail-head">
        <div>
          <h1>{{ t(`collection.${name}.title`) }}</h1>
          <p v-if="count" class="soft lead">{{ t(`collection.${name}.lead`) }}</p>
        </div>
        <slot v-if="count" name="actions" />
      </header>
      <NoticeBar :notice="check.notice" @close="close" />
      <div v-if="check.loadError" class="empty">
        <p role="alert">{{ check.loadError }}</p>
        <button class="btn-secondary" @click="check.load">{{ t('common.retry') }}</button>
      </div>
      <p v-else-if="count === null" class="empty" role="status">{{ t('common.loading') }}</p>
      <div v-else-if="count" class="table">
        <slot />
      </div>
      <div v-else class="empty" role="status">
        <EmptyArtwork place="collection" />
        <h2>{{ t(`collection.${name}.none`) }}</h2>
      </div>
    </section>
    <slot name="panel" />
  </div>
</template>

<style scoped>
.check-frame {
  display: flex;
  min-width: 0;
  min-height: 0;
}
.split-detail {
  flex: 1;
  container-type: inline-size;
}
.split-detail:focus {
  outline: none; /* the keyboard starts again from here, it is no control */
}
.lead {
  max-width: 76ch;
}
</style>

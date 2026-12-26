<script setup lang="ts">
// Four things that go wrong in a collection over time. The list on the left
// says where there is something to do, so nothing has to be scanned.
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'

import { api } from '../api/client'
import type { CollectionSummary } from '../api/types'
import EmptyArtwork from '../components/EmptyArtwork.vue'
import { describeError } from '../lib/errors'
import { useRefreshOnReturn } from '../lib/refresh'
import { COLLECTION_CHECKS, type CollectionCheck } from '../router'
import DuplicatesCheck from './collection/DuplicatesCheck.vue'
import MetadataCheck from './collection/MetadataCheck.vue'
import MissingCheck from './collection/MissingCheck.vue'
import UntaggedCheck from './collection/UntaggedCheck.vue'

/** an empty string when the address names no check */
const props = defineProps<{ check?: CollectionCheck | '' }>()
const { t } = useI18n()

const CHECKS = {
  duplicates: DuplicatesCheck,
  missing: MissingCheck,
  untagged: UntaggedCheck,
  metadata: MetadataCheck,
}
const summary = ref<CollectionSummary | null>(null)
const loadError = ref('')
/** without a choice in the address: the first check that found something. It
    stays open once it has nothing left, to say so. */
const first = ref<CollectionCheck>()
const open = computed(() => props.check || first.value)

async function load() {
  try {
    const found = await api.get<CollectionSummary>('/api/collection/summary')
    summary.value = found
    first.value ??= COLLECTION_CHECKS.find((name) => found[name])
    loadError.value = ''
  } catch (cause) {
    loadError.value = describeError(cause)
  }
}
useRefreshOnReturn(load)
</script>

<template>
  <div class="split">
    <nav class="split-list" :aria-label="t('nav.collection')">
      <p class="split-head total dim">
        {{ summary ? t('collection.tracks', summary.tracks) : t('common.loading') }}
      </p>
      <ul class="split-items">
        <li v-for="name in COLLECTION_CHECKS" :key="name">
          <router-link
            class="split-item with-count"
            :to="`/collection/${name}`"
            :aria-current="name === open ? 'page' : undefined"
          >
            <span class="name cut">{{ t(`collection.${name}.title`) }}</span>
            <span v-if="summary" class="state" :class="{ cue: summary[name] }">
              {{ summary[name] }}
            </span>
          </router-link>
        </li>
      </ul>
    </nav>

    <!-- kept: the tags picked in a check are still there on coming back -->
    <keep-alive v-if="open">
      <component :is="CHECKS[open]" @changed="load" />
    </keep-alive>
    <div v-else class="split-detail">
      <div v-if="loadError" class="empty">
        <p role="alert">{{ loadError }}</p>
        <button class="btn-secondary" @click="load">{{ t('common.retry') }}</button>
      </div>
      <div v-else-if="summary" class="empty">
        <EmptyArtwork place="collection" />
        <h2>{{ t('collection.fineTitle') }}</h2>
        <p>{{ t('collection.fineBody') }}</p>
        <p v-if="summary.unreachable" class="cue">{{ t('collection.unreachable', summary.unreachable) }}</p>
      </div>
    </div>
  </div>
</template>

<style scoped>
.total {
  padding-left: 18px;
}
</style>

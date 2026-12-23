<script setup lang="ts">
// Merge Rekordbox entries while leaving every audio file where it is.
import { computed, reactive } from 'vue'
import { useI18n } from 'vue-i18n'

import { api } from '../../api/client'
import type { DuplicateGroup, DuplicateList } from '../../api/types'
import { useCheck } from '../../lib/check'
import { fileName, formatDuration, trackName } from '../../lib/tracks'
import { useStatusStore } from '../../stores/status'
import CheckFrame from './CheckFrame.vue'

const emit = defineEmits<{ changed: [] }>()
const { t } = useI18n()
const status = useStatusStore()
const check = useCheck<DuplicateList>('/api/duplicates', () => emit('changed'))
const groups = computed(() => check.data?.groups)

/** the copy to keep, in the groups where the suggested one was not the right one */
const picked = reactive<Record<string, string>>({})
const keptIn = (group: DuplicateGroup) => picked[group.key] ?? group.keeper.content_id

function blocked(group: DuplicateGroup) {
  // An older engine could send the other files to the trash.
  if (group.blocked_reason === undefined || !check.data?.fingerprint) return 'unverified'
  if (group.blocked_reason) return group.blocked_reason
  const keeper = group.members.find((copy) => copy.content_id === keptIn(group))
  if (!keeper || keeper.file_missing) return 'unavailable'
  if (group.members.some((copy) => copy !== keeper && copy.cue_count > 0)) return 'cues'
  return null
}

function resolve(group: DuplicateGroup) {
  if (blocked(group) || check.busy || status.rbOpen) return
  return check.run(async () => {
    const keeper = keptIn(group)
    const others = group.members.map((copy) => copy.content_id).filter((id) => id !== keeper)
    await api.post('/api/duplicates/resolve', {
      keeper_content_id: keeper,
      loser_content_ids: others,
      fingerprint: check.data?.fingerprint,
    })
    status.acknowledge()
    return t('collection.duplicates.merged', others.length)
  })
}
const dismiss = (group: DuplicateGroup) =>
  check.run(async () => {
    await api.post('/api/duplicates/dismiss', { group_key: group.key })
    return t('collection.duplicates.dismissed')
  })
</script>

<template>
  <CheckFrame name="duplicates" :check="check" :count="groups?.length ?? null">
    <div class="table-body">
      <section v-for="group in groups" :key="group.key" :aria-label="trackName(group.members[0])">
        <header class="detail-head">
          <div>
            <h2 class="cut">{{ trackName(group.members[0]) }}</h2>
            <p v-if="blocked(group)" class="cue" role="status">
              {{ t(`errors.duplicate_${blocked(group)}`) }}
            </p>
            <p v-else class="soft">
              {{ t(`collection.duplicates.reason.${group.keeper.reason}`) }}
            </p>
          </div>
          <button class="btn-secondary" :disabled="check.busy" @click="dismiss(group)">
            {{ t('collection.duplicates.dismiss') }}
          </button>
          <button
            class="btn-play"
            :disabled="check.busy || status.rbOpen || !!blocked(group)"
            @click="resolve(group)"
          >
            {{
              status.rbOpen
                ? t('status.closeFirst')
                : t('collection.duplicates.keep', group.members.length - 1)
            }}
          </button>
        </header>
        <label
          v-for="copy in group.members"
          :key="copy.content_id"
          class="row"
          :data-selected="copy.content_id === keptIn(group)"
        >
          <input
            type="radio"
            :name="group.key"
            :checked="copy.content_id === keptIn(group)"
            :disabled="check.busy || !!group.blocked_reason"
            @change="picked[group.key] = copy.content_id"
          />
          <span class="cut" :title="copy.file_path ?? ''">
            {{ group.warning ? trackName(copy) : fileName(copy.file_path) }}
          </span>
          <span class="dim">{{ formatDuration(copy.duration_ms) }}</span>
          <span v-if="copy.file_missing" class="stop">{{ t('collection.duplicates.noFile') }}</span>
          <span v-else class="soft">{{ copy.bit_rate ? `${copy.bit_rate} kbps` : '' }}</span>
          <!-- what the others would lose: only named when there is some -->
          <span>{{ copy.play_count ? t('collection.duplicates.plays', copy.play_count) : '' }}</span>
          <span>{{ copy.cue_count ? t('collection.duplicates.cues', copy.cue_count) : '' }}</span>
          <span class="cut soft" :title="copy.tags.join(', ')">{{ copy.tags.join(', ') }}</span>
        </label>
      </section>
    </div>
  </CheckFrame>
</template>

<style scoped>
section + section {
  margin-top: 10px;
  border-top: 1px solid var(--line);
}
.row {
  grid-template-columns: 16px minmax(0, 3fr) 40px 64px 64px 64px minmax(0, 2fr);
  cursor: pointer;
}
</style>

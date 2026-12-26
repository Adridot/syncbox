<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

import { type PreviewTrack, previewFor, useAudioPreview } from '../lib/audioPreview'
import Icon from './Icon.vue'
import TrackSleeve from './TrackSleeve.vue'

const props = defineProps<{ track: PreviewTrack; tab?: number }>()
const { t } = useI18n()
const { current, failed, toggle } = useAudioPreview()
const target = computed(() => previewFor(props.track))
const active = computed(() => !!target.value && current.value?.target.key === target.value.key)
const playing = computed(() => active.value && !failed.value)
const name = computed(() => props.track.title || t('track.untitled'))
const label = computed(() =>
  t(playing.value ? 'deezer.pause' : 'deezer.play', { title: name.value }) +
  (target.value?.local ? '' : ' · Deezer'),
)
</script>

<template>
  <button
    v-if="target"
    type="button"
    class="listen"
    :class="{ playing }"
    :aria-label="label"
    :title="active && failed ? t('preview.unavailable') : label"
    :tabindex="tab"
    @click.stop="toggle(target, name)"
    @keydown.enter.stop
    @keydown.space.stop
  >
    <TrackSleeve :title="track.title" :artist="track.artist" :cover="track.cover_url" />
    <span class="control"><Icon :name="playing ? 'pause' : 'play'" /></span>
    <span v-if="active && failed" role="alert" class="sr-only">{{ t('preview.unavailable') }}</span>
  </button>
  <TrackSleeve v-else :title="track.title" :artist="track.artist" :cover="track.cover_url" />
</template>

<style scoped>
.listen {
  position: relative;
  display: inline-grid;
  flex: none;
  padding: 0;
  border: 0;
  border-radius: 4px;
  background: transparent;
  cursor: pointer;
}
.control {
  position: absolute;
  inset: 0;
  display: grid;
  place-items: center;
  border-radius: inherit;
  color: white;
  background: rgb(0 0 0 / 58%);
}
@media (hover: hover) {
  .listen:not(:hover, :focus-visible, .playing) .control {
    display: none;
  }
}
</style>

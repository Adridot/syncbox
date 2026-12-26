<script setup lang="ts">
// Follow a Spotify playlist: one field that searches yours or takes a link,
// and the Rekordbox tag its tracks will get.
import { computed, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'

import { api } from '../api/client'
import type { MyTag, Source, SpotifyPlaylist } from '../api/types'
import { describeError } from '../lib/errors'
import { usePlaylistLink } from '../lib/playlistLink'
import { namesake } from '../lib/tags'
import ModalShell from './ModalShell.vue'
import TagPicker from './TagPicker.vue'
import TrackSleeve from './TrackSleeve.vue'

const props = defineProps<{ followed: string[]; catalog: MyTag[] }>()
const emit = defineEmits<{ close: []; added: [source: Source] }>()
const { t } = useI18n()

// the field holds a link or words to look for
const { link: query, playlistId, preview, checking, linkError } = usePlaylistLink()
const mine = ref<SpotifyPlaylist[] | null>(null)
const picked = ref<SpotifyPlaylist | null>(null)
const tags = ref<string[]>([])
const busy = ref(false)
const failure = ref('')

onMounted(async () => {
  try {
    mine.value = (
      await api.get<{ playlists: SpotifyPlaylist[] }>('/api/spotify/playlists')
    ).playlists.filter((one) => !props.followed.includes(one.spotify_playlist_id))
  } catch (cause) {
    failure.value = describeError(cause)
  }
})

const found = computed<SpotifyPlaylist[]>(() => {
  if (playlistId.value)
    return preview.value ? [{ ...preview.value, spotify_playlist_id: playlistId.value }] : []
  const words = query.value.trim().toLowerCase()
  return (mine.value ?? []).filter((one) => one.name.toLowerCase().includes(words))
})
// never keep a choice that left the screen; a link is a choice in itself
watch(found, (list) => {
  if (!picked.value || !list.includes(picked.value))
    picked.value = (playlistId.value && list[0]) || null
})
// most playlists carry the name of their tag
watch(picked, (one) => {
  const same = one && namesake(one.name, props.catalog)
  tags.value = same ? [same] : []
})

async function follow() {
  if (!picked.value) return
  busy.value = true
  failure.value = ''
  try {
    emit(
      'added',
      await api.post<Source>('/api/sources', {
        spotify_playlist_id: picked.value.spotify_playlist_id,
        name: picked.value.name,
        tags: tags.value,
        cover_url: picked.value.image_url,
      }),
    )
  } catch (cause) {
    failure.value = describeError(cause)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <ModalShell :title="t('follow.title')" :busy="busy" @close="emit('close')">
    <input
      v-model="query"
      :aria-label="t('follow.search')"
      :placeholder="t('follow.search')"
      autocomplete="off"
      :spellcheck="false"
    />
    <p v-if="linkError || failure" class="field-error" role="alert">{{ linkError || failure }}</p>
    <p v-else-if="checking || !mine">{{ t('common.loading') }}</p>
    <p v-else-if="!found.length">{{ t('follow.nothing') }}</p>
    <ul v-if="found.length">
      <li v-for="one in found" :key="one.spotify_playlist_id">
        <label class="choice">
          <input v-model="picked" type="radio" name="playlist" :value="one" />
          <TrackSleeve :title="one.name" :artist="null" :cover="one.image_url" />
          <span class="playlist">
            <b class="cut" :title="one.name">{{ one.name }}</b>
            <span v-if="one.owner" class="dim cut">{{ one.owner }}</span>
          </span>
          <span class="dim">{{ t('events.tracks', one.tracks_total) }}</span>
        </label>
      </li>
    </ul>
    <div v-if="picked" class="field">
      <span class="field-label">{{ t('tags.ofPlaylist') }}</span>
      <TagPicker v-model="tags" :catalog="catalog" :label="t('tags.add')" />
    </div>
    <template #foot>
      <button class="btn-secondary" :disabled="busy" @click="emit('close')">{{ t('common.cancel') }}</button>
      <button class="btn-primary" :disabled="busy || !picked" @click="follow">
        {{ t('follow.confirm') }}
      </button>
    </template>
  </ModalShell>
</template>

<style scoped>
ul {
  display: flex;
  flex-direction: column;
  gap: 6px;
  max-height: 280px;
  margin: 0;
  padding: 0;
  overflow-y: auto;
  list-style: none;
}
.choice {
  align-items: center;
  border: 0;
}
.choice:hover {
  background: var(--bg-high);
}
.playlist {
  display: grid;
  flex: 1;
  min-width: 0;
}
</style>

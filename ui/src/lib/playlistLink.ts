/* A pasted link to a Spotify playlist, and what is behind it. */

import { computed, ref, watch } from 'vue'

import { api } from '../api/client'
import type { PlaylistPreview } from '../api/types'
import { describeError } from './errors'
import { extractPlaylistId } from './spotify'

export function usePlaylistLink() {
  const link = ref('')
  const playlistId = computed(() => extractPlaylistId(link.value))
  const preview = ref<PlaylistPreview | null>(null)
  const checking = ref(false)
  const linkError = ref('')

  watch(link, async () => {
    const id = playlistId.value
    preview.value = null
    linkError.value = ''
    checking.value = Boolean(id)
    if (!id) return
    try {
      const found = await api.get<PlaylistPreview>(`/api/spotify/playlists/${id}/preview`)
      if (id === playlistId.value) preview.value = found
    } catch (cause) {
      if (id === playlistId.value) linkError.value = describeError(cause)
    } finally {
      if (id === playlistId.value) checking.value = false
    }
  })
  return { link, playlistId, preview, checking, linkError }
}

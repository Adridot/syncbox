/* Connecting Spotify: the consent page opens in the browser, then the status
   is read until the answer lands, for two minutes at most. */

import { onBeforeUnmount, ref } from 'vue'
import { useI18n } from 'vue-i18n'

import { api, ApiError } from '../api/client'
import { describeError } from './errors'
import { openExternal } from '../shell'
import { useStatusStore } from '../stores/status'

export function useSpotifyConnect() {
  const { t } = useI18n()
  const status = useStatusStore()
  const connecting = ref(false)
  const error = ref<string | null>(null)
  let cancelled = false
  onBeforeUnmount(() => {
    cancelled = true
  })

  async function connect() {
    connecting.value = true
    error.value = null
    try {
      const { url } = await api.get<{ url: string }>('/api/spotify/authorize')
      await openExternal(url)
      await status.refresh()
      for (
        let attempt = 0;
        attempt < 60 && !cancelled && status.spotifyAuthorizationPending;
        attempt++
      ) {
        await new Promise((resolve) => setTimeout(resolve, 2000))
        await status.refresh()
      }
      if (!cancelled && status.spotifyAuthorizationResult !== 'ok')
        error.value = t(
          status.spotifyAuthorizationResult === 'error'
            ? 'spotifyAccount.refused'
            : 'spotifyAccount.timeout',
        )
    } catch (cause) {
      error.value =
        cause instanceof ApiError && cause.code === 'oauth_callback_port_in_use'
          ? t('spotifyAccount.portInUse')
          : describeError(cause)
    } finally {
      connecting.value = false
    }
  }

  return { connecting, error, connect }
}

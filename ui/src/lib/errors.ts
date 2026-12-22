import { ApiError, NetworkError } from '../api/client'
import { i18n } from '../i18n'

/** The one wording of a failed request, for every screen. Codes the app can
    explain have a sentence under `errors.*`; otherwise the engine's own
    message is shown rather than nothing. */
export function describeError(cause: unknown): string {
  const { t } = i18n.global
  if (cause instanceof NetworkError) return t('errors.network')
  if (cause instanceof ApiError) {
    if (cause.code === 'spotify_api_error' && cause.body.status_code === 404)
      return t('errors.spotify_playlist_refused')
    if (cause.code === 'missing_tags') return t('errors.missing_tags', { tags: cause.body.tags })
    return explain(cause.message) ?? explain(cause.code) ?? cause.message
  }
  return cause instanceof Error ? cause.message : String(cause)
}

/** The sentence for an engine reason code, or null when there is none. */
export function explain(code: string): string | null {
  const { t, te } = i18n.global
  return /^\w+$/.test(code) && te(`errors.${code}`) ? t(`errors.${code}`) : null
}

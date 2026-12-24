import { ApiError, NetworkError } from '../api/client'
import { i18n } from '../i18n'

/** The one wording of a failed request, for every screen. Codes the app can
    explain have a sentence under `errors.*`; otherwise the engine's own words
    are given for what they are, a technical detail in English. */
export function describeError(cause: unknown): string {
  const { t } = i18n.global
  if (cause instanceof NetworkError) return t('errors.network')
  if (cause instanceof ApiError) {
    if (cause.code === 'spotify_api_error' && cause.body.status_code === 404)
      return t('errors.spotify_playlist_refused')
    if (cause.code === 'missing_tags') return t('errors.missing_tags', { tags: cause.body.tags })
    if (cause.code === 'spotify_api_error')
      return explain(cause.message) ?? t('errors.spotify_api', { status: cause.body.status_code })
    return explain(cause.message) ?? explain(cause.code) ?? t('errors.unexplained', { detail: cause.message })
  }
  return cause instanceof Error ? cause.message : String(cause)
}

/** The sentence for an engine reason code, or null when there is none. */
export function explain(code: string): string | null {
  const { t, te } = i18n.global
  return /^\w+$/.test(code) && te(`errors.${code}`) ? t(`errors.${code}`) : null
}

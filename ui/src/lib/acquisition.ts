/* Pure helpers around the engine's download jobs; the queue itself is
   mirrored in stores/downloads.ts. */

import { i18n } from '../i18n'
import { explain } from './errors'

export interface AcquisitionState {
  phase: 'queued' | 'running' | 'downloaded' | 'failed'
  error?: string
  /** 0 = the 128 kbps fallback, 1 = 320 kbps */
  quality?: number
  sourceProperties?: string | null
  outputProperties?: string | null
  processing?: string | null
}

export interface AcquisitionJob {
  id: number
  scope: string
  ref: string
  status: string
  error?: string | null
  quality?: number | null
  event_track_id?: number | null
  library_track_id?: number | null
  processing?: string | null
  source_properties?: string | null
  output_properties?: string | null
}

export const isActive = (job: AcquisitionJob) => job.status === 'queued' || job.status === 'running'

export function stateOf(job: AcquisitionJob): AcquisitionState {
  if (isActive(job)) return { phase: job.status as 'queued' | 'running' }
  if (job.status !== 'downloaded' && job.status !== 'relinked')
    return { phase: 'failed', error: job.error ?? undefined }
  return {
    phase: 'downloaded',
    quality: job.quality ?? undefined,
    ...(job.output_properties && {
      sourceProperties: job.source_properties,
      outputProperties: job.output_properties,
      processing: job.processing,
    }),
  }
}

/** Why a download failed, in plain words. Unknown reasons pass through: they
    carry diagnostic detail. */
export function acquisitionError(error: string | undefined): string {
  if (!error) return ''
  const { t } = i18n.global
  if (error.startsWith('streamrip_NonStreamableError')) return t('errors.not_streamable')
  if (error.startsWith('streamrip_AuthenticationError')) return t('errors.deezer_session_expired')
  if (error.startsWith('downloaded_file_is_not_full_track')) return t('errors.not_full_track')
  if (/^isrc_(not_resolved|lookup_failed)/.test(error)) return t('errors.isrc_not_found')
  return explain(error) ?? error
}

/** Measured source and output values stay separate after a conversion. */
export function acquisitionDetails(state?: AcquisitionState): string {
  if (!state?.outputProperties) return ''
  const { t } = i18n.global
  try {
    const source = JSON.parse(state.sourceProperties ?? '{}')
    const output = JSON.parse(state.outputProperties)
    const kbps = Number(source.bitrate_kbps)
    const lines = [
      t('track.sourceQuality', {
        codec: source.codec || '?',
        bitrate: kbps > 0 ? `${Math.round(kbps)} kbps` : '?',
      }),
      t('track.outputQuality', {
        codec: output.codec || '?',
        rate: Number(output.sample_rate) > 0 ? `${Number(output.sample_rate)} Hz` : '?',
      }),
    ]
    if (state.processing === 'transcode') lines.push(t('track.transcoded'))
    return lines.join('\n')
  } catch {
    return ''
  }
}

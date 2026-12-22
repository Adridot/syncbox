/* What a track needs, in one vocabulary for every screen. */

import { i18n } from '../i18n'
import type { AcquisitionState } from './acquisition'

/** done = in Rekordbox, ready = written by the next apply, todo = waiting for
    the user, busy = downloading, off = set aside. */
export type Tone = 'done' | 'ready' | 'todo' | 'busy' | 'off'

const TONES: Record<string, Tone> = {
  applied: 'done',
  imported: 'done',
  matched: 'ready',
  ready: 'ready',
  to_tag: 'ready',
  ignored: 'off',
  removed: 'off',
  removed_upstream: 'off',
  removed_from_source: 'off',
}

export const isDownloading = (download?: AcquisitionState) =>
  download?.phase === 'queued' || download?.phase === 'running'

export function toneOf(status: string, download?: AcquisitionState): Tone {
  return isDownloading(download) ? 'busy' : (TONES[status] ?? 'todo')
}

export function stateLabel(status: string, download?: AcquisitionState): string {
  const { t, te } = i18n.global
  if (isDownloading(download)) return t(`track.${download?.phase}`)
  // Deezer's fallback quality: worth knowing before playing it on a big system
  if (status === 'ready' && download?.quality === 0) return t('track.low_quality')
  return t(te(`track.${status}`) ? `track.${status}` : 'track.missing')
}

export function formatDuration(ms: number | null | undefined): string {
  if (!ms) return ''
  const total = Math.round(ms / 1000)
  return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, '0')}`
}

/** Told apart by nothing one can see: extra or special spaces, an accent
    written as a letter plus a mark. */
export function looksSame(a: string, b: string): boolean {
  const seen = (text: string) => text.normalize('NFC').replace(/\s+/g, ' ').trim()
  return seen(a) === seen(b)
}

export const fileName = (path?: string | null) => path?.split('/').pop() ?? ''

/** "61 MB", "1.4 GB", in the words of the language */
export function formatSize(bytes = 0): string {
  const big = bytes >= 1e9
  return new Intl.NumberFormat(i18n.global.locale.value, {
    style: 'unit',
    unit: big ? 'gigabyte' : 'megabyte',
    maximumFractionDigits: big ? 1 : 0,
  }).format(bytes / (big ? 1e9 : 1e6))
}

export const trackName = (track: { title?: string | null; artist?: string | null }) =>
  [track.artist, track.title].filter(Boolean).join(' - ')

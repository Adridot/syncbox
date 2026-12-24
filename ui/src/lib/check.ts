/* What the four checks of the collection have in common: read a list, change
   Rekordbox, say how it went, read the list again. */

import { shallowReactive } from 'vue'

import { api } from '../api/client'
import type { Unreachable } from '../api/types'
import type { Notice } from '../components/NoticeBar.vue'
import { i18n } from '../i18n'
import { describeError } from './errors'
import { useRefreshOnReturn } from './refresh'

/** What a check would write, read before it is confirmed (ReviewPanel). */
export interface CheckPlan {
  /** one per track: `effect` is what is written of it, in words unless the check
      has its own slot. Another one is something else to write. */
  lines: Array<{ id: string; name: string; effect: string }>
  /** what is sent: another one is another plan */
  review: object
  /** why it cannot be written at all, in words */
  blocked?: string
}

export function useCheck<T>(path: string, changed: () => void) {
  const check = shallowReactive({
    data: null as T | null,
    loadError: '',
    notice: null as Notice | null,
    busy: false,
    checking: false,

    /** false when it could not be read */
    async load(): Promise<boolean> {
      try {
        check.data = await api.get<T>(path)
        check.loadError = ''
        return true
      } catch (cause) {
        check.loadError = describeError(cause)
        return false
      }
    },
    /** Asked for, once a drive is back. `still` says what did not come back. */
    async again(still: () => string): Promise<void> {
      if (check.checking) return // not disabled: the keyboard stays on the button
      check.checking = true
      check.notice = null
      const text = (await check.load()) && still()
      if (text) check.notice = { tone: 'info', text }
      check.checking = false
      changed()
    },
    /** `request` resolves to the sentence that says what was done. */
    async run(request: () => Promise<string>): Promise<void> {
      check.busy = true
      check.notice = null
      try {
        check.notice = { tone: 'success', text: await request() }
      } catch (cause) {
        check.notice = { tone: 'error', text: describeError(cause) }
      }
      await check.load()
      check.busy = false
      changed()
    },
  })
  useRefreshOnReturn(async () => void (await check.load()))
  return check
}

/** Where a file is that the engine cannot reach, or that it does not find. */
export function whereIs(copy: { file_missing?: boolean; unreachable?: Unreachable | null }): string {
  const { t } = i18n.global
  if (copy.unreachable) return t(`collection.reach.${copy.unreachable.reason}`, { name: copy.unreachable.name })
  return copy.file_missing ? t('collection.duplicates.noFile') : ''
}
export type Check = ReturnType<typeof useCheck<unknown>>

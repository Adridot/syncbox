/* What the four checks of the collection have in common: read a list, change
   Rekordbox, say how it went, read the list again. */

import { shallowReactive } from 'vue'

import { api } from '../api/client'
import type { Notice } from '../components/NoticeBar.vue'
import { describeError } from './errors'
import { useRefreshOnReturn } from './refresh'

/** What a check would write, read before it is confirmed (ReviewPanel). */
export interface CheckPlan {
  /** one per track: `effect` is what is written of it, in words */
  lines: Array<{ id: string; name: string; effect: string }>
  /** what is sent: another one is another plan */
  review: object
}

export function useCheck<T>(path: string, changed: () => void) {
  const check = shallowReactive({
    data: null as T | null,
    loadError: '',
    notice: null as Notice | null,
    busy: false,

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
export type Check = ReturnType<typeof useCheck<unknown>>

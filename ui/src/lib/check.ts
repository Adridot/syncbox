/* What the four checks of the collection have in common: read a list, change
   Rekordbox, say how it went, read the list again. */

import { shallowReactive } from 'vue'

import { api } from '../api/client'
import type { Notice } from '../components/NoticeBar.vue'
import { describeError } from './errors'
import { useRefreshOnReturn } from './refresh'

export function useCheck<T>(path: string, changed: () => void) {
  const check = shallowReactive({
    data: null as T | null,
    loadError: '',
    notice: null as Notice | null,
    busy: false,

    async load(): Promise<void> {
      try {
        check.data = await api.get<T>(path)
        check.loadError = ''
      } catch (cause) {
        check.loadError = describeError(cause)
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
  useRefreshOnReturn(check.load)
  return check
}
export type Check = ReturnType<typeof useCheck<unknown>>

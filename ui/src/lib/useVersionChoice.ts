/* Which entry of the collection a track is. The engine proposes, the user
   decides, and the automatic matching never undoes it. */

import { onMounted, ref } from 'vue'

import { api } from '../api/client'
import type { MatchCandidate } from '../api/types'
import { describeError } from './errors'

export function useVersionChoice(
  /** address of the track: /api/events/1/tracks/2 or /api/library/tracks/2 */
  path: string,
  preselect: (candidates: MatchCandidate[]) => string | null,
  chosen: () => void,
) {
  const candidates = ref<MatchCandidate[] | null>(null)
  const otherRequests = ref<Array<{ name: string; position: number }>>([])
  const selected = ref<string | null>(null)
  const busy = ref(false)
  const error = ref('')

  async function load() {
    error.value = ''
    try {
      const result = await api.get<{
        candidates: MatchCandidate[]
        other_requests?: typeof otherRequests.value
      }>(`${path}/candidates`)
      candidates.value = result.candidates
      otherRequests.value = result.other_requests ?? []
      selected.value = preselect(candidates.value)
    } catch (cause) {
      error.value = describeError(cause)
    }
  }
  onMounted(load)

  /** null = none of them */
  async function choose(contentId: string | null) {
    if (busy.value) return
    busy.value = true
    error.value = ''
    try {
      await api.post(`${path}/match`, { content_id: contentId })
      chosen()
    } catch (cause) {
      error.value = describeError(cause)
    } finally {
      busy.value = false
    }
  }
  return { candidates, otherRequests, selected, busy, error, choose, load }
}

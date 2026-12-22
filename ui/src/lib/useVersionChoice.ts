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
  const selected = ref<string | null>(null)
  const busy = ref(false)
  const error = ref('')

  onMounted(async () => {
    try {
      candidates.value = (
        await api.get<{ candidates: MatchCandidate[] }>(`${path}/candidates`)
      ).candidates
      selected.value = preselect(candidates.value)
    } catch (cause) {
      error.value = describeError(cause)
    }
  })

  /** null = none of them */
  async function choose(contentId: string | null) {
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
  return { candidates, selected, busy, error, choose }
}
